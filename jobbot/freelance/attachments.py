"""The customer's files: download, scan for viruses, read as plain text. Runs only on the server, never on the owner's computer.

A file is never run: it is saved to a temporary folder, checked with ClamAV (clamscan), and only if the scan says clean it
is read: documents and texts in extract_worker, pictures by the model, video and sound through ffmpeg (media.py) and the
model. Anything else, anything big, anything the scanner could not check, is not read and the card says so. Kwork lets a file be downloaded only when logged in, so the
session cookie of a separate bot account is needed (KWORK_COOKIE in .env)."""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests

from .. import llm, settings
from . import media

MAX_FILES = 8
MAX_BYTES = 5 * 1024 * 1024       # documents
IMAGE_BYTES = 20 * 1024 * 1024
MEDIA_BYTES = 100 * 1024 * 1024   # video and sound
DOCUMENTS = {".docx", ".pdf", ".xlsx", ".pptx", ".odt", ".ods", ".odp", ".txt", ".md", ".csv", ".html", ".htm", ".json", ".svg", ".xml", ".yaml", ".yml"}
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
READABLE = DOCUMENTS | IMAGES | media.VIDEO | media.AUDIO
FRAMES_PER_REQUEST = 10
DEADLINE = 600                    # seconds for the files of one order: the cards of other orders wait for this pass
MODEL_DOWN = "модель не ответила"   # in the note: run.py does not keep such a note while the chat model is down too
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
        # without these the scanner skips a big file and calls it clean
        limits = [f"--max-filesize={MEDIA_BYTES // (1024 * 1024) + 1}M", "--max-scansize=400M", "--alert-exceeds-max=yes"]
        done = subprocess.run([exe, "--no-summary", *limits, str(path)], capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return "unchecked", "антивирус не ответил"
    if done.returncode == 0:
        return "clean", ""
    if done.returncode == 1:
        match = re.search(r": (.+) FOUND", done.stdout)
        if match and "Limits.Exceeded" in match.group(1):
            return "unchecked", "слишком большой для антивируса"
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
    return done.stdout[:llm.ATTACH_CHARS * 4].decode("utf-8", "replace").strip() if done.returncode == 0 else ""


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


def _download(url: str, dest: Path, cookie: str, max_bytes: int = MAX_BYTES) -> None:
    host = urlparse(url).hostname or ""
    if host not in HOSTS or not url.startswith("https://"):
        raise ValueError("ссылка не на kwork.ru")
    headers = {"Cookie": cookie, "User-Agent": user_agent()}
    for _ in range(4):
        with requests.get(url, headers=headers, proxies=proxies(), timeout=30, stream=True, allow_redirects=False) as r:
            if r.status_code in (301, 302, 303, 307, 308):
                location = r.headers.get("location")
                if not location:
                    raise ValueError("переадресация без адреса")
                target = urljoin(url, location)
                to = urlparse(target)
                if to.hostname in HOSTS:  # the login page or the order page: what a guest gets instead of the file
                    raise LoginNeeded(target)
                if to.scheme != "https" or not (to.hostname or "").endswith(".kwork.ru"):
                    raise ValueError("ссылка не на kwork.ru")
                # Kwork's file server (cdn-edge.kwork.ru) needs no login, so it is not given the cookie
                url, headers = target, {"User-Agent": user_agent()}
                continue
            r.raise_for_status()
            size = 0
            with open(dest, "wb") as out:
                for chunk in r.iter_content(65536):
                    size += len(chunk)
                    if size > max_bytes:
                        raise ValueError(f"файл больше {max_bytes // (1024 * 1024)} МБ")
                    out.write(chunk)
            return
    raise ValueError("слишком много переадресаций")


def limit(ext: str) -> int:
    return IMAGE_BYTES if ext in IMAGES else MEDIA_BYTES if ext in media.VIDEO | media.AUDIO else MAX_BYTES


def process(files: list[dict], usage: list | None = None) -> tuple[str, str]:
    """(note for the card, text read from the files). Raises LoginNeeded when the cookie does not work. `usage` collects
    what the model calls cost, ready for store.log_usage."""
    notes, texts, owners = [], [], []  # owners: which note each block of text belongs to
    usage = [] if usage is None else usage
    cookie = settings.get("KWORK_COOKIE")
    started = time.monotonic()
    with tempfile.TemporaryDirectory(dir=_tmp_root()) as tmp:
        for i, f in enumerate(files[:MAX_FILES]):
            name = str(f.get("name") or "file")
            ext = Path(name).suffix.lower()
            if len(name) > 60:  # eight long names would not fit into a card
                name = name[:40] + "..." + name[-15:]
            if ext not in READABLE:
                notes.append(f"{name}: не открывал (тип {ext or 'неизвестен'})")
            elif (f.get("size") or 0) > limit(ext):
                notes.append(f"{name}: не открывал (больше {limit(ext) // (1024 * 1024)} МБ)")
            elif not cookie:
                notes.append(f"{name}: не скачан (нет входа в Kwork)")
            elif time.monotonic() - started > DEADLINE:
                notes.append(f"{name}: не смотрел (не хватило времени)")
            else:
                first = len(texts)
                notes.append(_one(f, Path(tmp) / f"f{i}{ext}", name, cookie, texts, usage, started + DEADLINE))
                owners += [len(notes) - 1] * (len(texts) - first)
    if len(files) > MAX_FILES:
        notes.append(f"ещё файлов: {len(files) - MAX_FILES}, не смотрел")
    cut = _fair(texts, llm.ATTACH_CHARS - 2 * len(texts))
    for i in sorted({owner for owner, whole, part in zip(owners, texts, cut) if len(part) < len(whole)}):
        notes[i] += " (не весь текст: слишком длинный)"
    return "; ".join(notes), "\n\n".join(cut)


def _fair(texts: list[str], total: int) -> list[str]:
    """Cuts the texts to `total` characters together: the short ones stay whole, the long ones share what is left."""
    out, left = list(texts), total
    for done, i in enumerate(sorted(range(len(texts)), key=lambda i: len(texts[i]))):
        out[i] = texts[i][: left // (len(texts) - done)]
        left -= len(out[i])
    return out


def _one(f: dict, path: Path, name: str, cookie: str, texts: list, usage: list, until: float) -> str:
    try:
        _download(f["url"], path, cookie, limit(path.suffix))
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
        if path.suffix in IMAGES:
            blocks, how = _picture(path, usage)
        elif path.suffix in media.VIDEO | media.AUDIO:
            blocks, how = _recording(path, usage, until)
        else:
            blocks, how = [("", extract(path))], ""
    except RuntimeError:  # the model is down: the card says so, the pass goes on
        return f"{name}: не прочитал ({MODEL_DOWN})"
    except Exception as e:  # a stranger's file must never stop the pass, or it would be tried again every 5 minutes
        print(f"attachment {path.suffix}: {type(e).__name__}: {e}", file=sys.stderr)
        return f"{name}: не прочитал (ошибка)"
    path.unlink(missing_ok=True)  # eight videos must not pile up on the disk
    blocks = [(part, text) for part, text in blocks if text]
    if not blocks:
        return f"{name}: проверен, {how or 'текста не нашёл'}"
    texts.extend(f"[Файл {name}{part}]\n{text}" for part, text in blocks)
    return f"{name}: проверен антивирусом, прочитан" + (f" ({how})" if how else "")


def _mime(data: bytes) -> str:
    for start, mime in ((b"\x89PNG", "image/png"), (b"\xff\xd8", "image/jpeg"), (b"GIF8", "image/gif")):
        if data.startswith(start):
            return mime
    return "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else ""


def _picture(path: Path, usage: list) -> tuple[list, str]:
    data = path.read_bytes()
    mime = _mime(data)
    if not mime:
        return [], "не прочитал: это не картинка"
    text, spent = llm.see([(mime, data)])
    usage.append(spent)
    return [("", text)], ""


def _recording(path: Path, usage: list, until: float) -> tuple[list, str]:
    """([(part of the block title, text)], what was read) of a video or a sound file. A batch of frames or a piece of
    sound may fail alone: the rest is kept."""
    screen, said, failed, late = [], [], False, False
    video = path.suffix in media.VIDEO
    frames, whole = media.frames(path) if video else ([], True)
    for i in range(0, len(frames), FRAMES_PER_REQUEST):
        if time.monotonic() > until:
            late = True
            break
        try:
            text, spent = llm.see([("image/jpeg", frame) for frame in frames[i:i + FRAMES_PER_REQUEST]])
        except RuntimeError:
            failed = True
            continue
        usage.append(spent)
        screen.append(text)
    for piece in media.sound(path):
        if time.monotonic() > until:
            late = True
            break
        try:
            words, spent = llm.transcribe(piece)
        except RuntimeError:
            failed = True
            continue
        usage.append(spent)
        said.append(words)
    screen, voice = "\n".join(t for t in screen if t), " ".join(w for w in said if w)
    if not screen and not voice:
        if failed:
            raise RuntimeError("no model")
        return [], "не хватило времени" if late else "не смог прочитать"
    how = [] if not video else ["кадры и голос" if screen and voice else "только кадры" if screen else "только голос"]
    if not whole:
        how.append("кадры не со всего видео")
    if failed:
        how.append(f"часть пропущена: {MODEL_DOWN}")
    if late:
        how.append("не всё: не хватило времени")
    heard = "авторасшифровка"   # the recognizer mishears names and terms: the model should know this is not the customer's writing
    blocks = [(", на экране", screen), (f", голос, {heard}", voice)] if video else [(f", {heard}", voice)]
    return blocks, ", ".join(how)


def _tmp_root() -> str:
    root = settings.DATA_DIR / "attach"
    root.mkdir(parents=True, exist_ok=True)
    return str(root)
