"""The customer's files: download, scan for viruses, read as plain text. Runs only on the server, never on the owner's computer.

A file is never opened or run: it is saved to a temporary folder, checked with ClamAV (clamscan), and only if the scan says
clean its text is taken out (docx as a zip of XML, pdf with pypdf, plain text as it is). Anything else, anything big, anything
the scanner could not check, is not read and the card says so. Kwork lets a file be downloaded only when logged in, so the
session cookie of a separate bot account is needed (KWORK_COOKIE in .env)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests

from .. import settings

MAX_FILES = 3
MAX_BYTES = 5 * 1024 * 1024
MAX_TEXT = 6000                   # characters of one file that go to the model
READABLE = {".docx", ".pdf", ".txt", ".md", ".csv"}
HOSTS = {"kwork.ru", "www.kwork.ru"}


class LoginNeeded(Exception):
    """The exchange sent us to the login page: the cookie is missing or has expired."""


def _scanner() -> str | None:
    return shutil.which(settings.get("CLAMSCAN", "clamscan"))


def scan(path: Path) -> tuple[str, str]:
    """('clean' | 'infected' | 'unchecked', detail). Unchecked means the scanner is missing or failed: the file is not read."""
    exe = _scanner()
    if not exe:
        return "unchecked", "антивирус не установлен"
    try:
        done = subprocess.run([exe, "--no-summary", str(path)], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired):
        return "unchecked", "антивирус не ответил"
    if done.returncode == 0:
        return "clean", ""
    if done.returncode == 1:
        match = re.search(r": (.+) FOUND", done.stdout)
        return "infected", match.group(1) if match else "угроза"
    return "unchecked", "антивирус вернул ошибку"


WORKER = Path(__file__).with_name("extract_worker.py")


def extract(path: Path) -> str:
    """Plain text of a file that has already passed the scan, read in a separate process: no network (unshare, when the
    system allows it), an empty environment without the bot's secrets, limits on memory, time and output (extract_worker).
    Empty when nothing could be read or the process failed."""
    cmd = [sys.executable, "-I", str(WORKER), str(path)]
    unshare = shutil.which("unshare")
    if unshare and subprocess.run([unshare, "-rn", "true"], capture_output=True).returncode == 0:
        cmd = [unshare, "-rn", *cmd]
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    try:
        done = subprocess.run(cmd, capture_output=True, timeout=30, env=env, cwd=str(path.parent))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout[:MAX_TEXT * 4].decode("utf-8", "replace").strip() if done.returncode == 0 else ""


def proxies() -> dict | None:
    """Kwork ties a session to the address it was opened from, so files are fetched through the same proxy the browser used (PROXY_URL)."""
    url = settings.get("PROXY_URL")
    if not url:
        return None
    url = url.replace("socks5://", "socks5h://", 1)
    return {"http": url, "https": url}


def user_agent() -> str:
    """The same User-Agent as the browser the cookie was copied from (KWORK_USER_AGENT)."""
    return settings.get("KWORK_USER_AGENT") or "Mozilla/5.0"


def _download(url: str, dest: Path, cookie: str) -> None:
    host = urlparse(url).hostname or ""
    if host not in HOSTS or not url.startswith("https://"):
        raise ValueError("ссылка не на kwork.ru")
    with requests.get(url, headers={"Cookie": cookie, "User-Agent": user_agent()}, proxies=proxies(), timeout=30, stream=True, allow_redirects=False) as r:
        if r.status_code in (301, 302, 303, 307, 308):
            raise LoginNeeded(r.headers.get("location", ""))
        r.raise_for_status()
        size = 0
        with open(dest, "wb") as out:
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("файл больше 5 МБ")
                out.write(chunk)


def process(files: list[dict]) -> tuple[str, str]:
    """(note for the card, text read from the files). Raises LoginNeeded when the cookie does not work."""
    notes, texts = [], []
    cookie = settings.get("KWORK_COOKIE")
    with tempfile.TemporaryDirectory(dir=_tmp_root()) as tmp:
        for i, f in enumerate(files[:MAX_FILES]):
            name = str(f.get("name") or "file")
            ext = Path(name).suffix.lower()
            if ext not in READABLE:
                notes.append(f"{name}: не открывал (тип {ext or 'неизвестен'})")
            elif (f.get("size") or 0) > MAX_BYTES:
                notes.append(f"{name}: не открывал (больше 5 МБ)")
            elif not cookie:
                notes.append(f"{name}: не скачан (нет входа в Kwork)")
            else:
                notes.append(_one(f, Path(tmp) / f"f{i}{ext}", name, cookie, texts))
    if len(files) > MAX_FILES:
        notes.append(f"ещё файлов: {len(files) - MAX_FILES}, не смотрел")
    return "; ".join(notes), "\n\n".join(texts)


def _one(f: dict, path: Path, name: str, cookie: str, texts: list) -> str:
    try:
        _download(f["url"], path, cookie)
    except LoginNeeded:
        raise
    except (OSError, ValueError, requests.RequestException) as e:
        return f"{name}: не скачан ({e})"
    verdict, detail = scan(path)
    if verdict == "infected":
        return f"{name}: ВИРУС ({detail}), удалён, не открывайте его у заказчика"
    if verdict != "clean":
        return f"{name}: не читал ({detail})"
    try:
        text = extract(path)
    except OSError:
        text = ""
    if not text:
        return f"{name}: проверен, текста не нашёл"
    texts.append(f"[Файл {name}]\n{text}")
    return f"{name}: проверен антивирусом, прочитан"


def _tmp_root() -> str:
    root = settings.DATA_DIR / "attach"
    root.mkdir(parents=True, exist_ok=True)
    return str(root)
