"""Reads the text out of one customer file. Runs as a separate process (see attachments.extract): no network, an empty
environment (no secrets), hard limits on memory, time and output. Imports nothing from the bot, only the standard library
and, for pdf, pypdf. Usage: python -I extract_worker.py <file>; the text goes to stdout, a failure to a non-zero exit code."""
import re
import sys
import zipfile
from pathlib import Path

MAX_UNPACKED = 25 * 1024 * 1024   # a docx is a zip: stop a zip bomb
MAX_TEXT = 6000                   # characters that go to the model


def limit() -> None:
    try:
        import resource
    except ImportError:   # Windows: the parent's timeout is the only limit there
        return
    for name, value in (("RLIMIT_AS", 768 * 1024 * 1024), ("RLIMIT_CPU", 20), ("RLIMIT_FSIZE", 0), ("RLIMIT_CORE", 0)):
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError):
            pass


def clean(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()[:MAX_TEXT]


def extract(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".docx":
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                return ""
            xml = z.read("word/document.xml").decode("utf-8", "replace")
        xml = re.sub(r"</w:p>", "\n", xml)
        text = re.sub(r"<[^>]+>", "", xml)
        return clean(text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))
    if ext == ".pdf":
        from pypdf import PdfReader
        return clean("\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages[:15]))
    raw = path.read_bytes()
    for encoding in ("utf-8", "cp1251"):
        try:
            return clean(raw.decode(encoding))
        except UnicodeDecodeError:
            continue
    return ""


def main() -> int:
    limit()
    try:
        text = extract(Path(sys.argv[1]))
    except Exception:   # any broken or hostile file: no text, not a crash of the caller
        return 2
    sys.stdout.buffer.write(text.encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
