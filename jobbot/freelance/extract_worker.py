"""Reads the text out of one customer file. Runs as a separate process (see attachments.extract): no network, an empty
environment (no secrets), hard limits on memory, time and output. Imports nothing from the bot, only the standard library
and, for pdf, pypdf. Usage: python -I extract_worker.py <file>; the text goes to stdout, a failure to a non-zero exit code."""
import html
import re
import sys
import zipfile
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree

MAX_UNPACKED = 25 * 1024 * 1024   # office documents are zips: stop a zip bomb
MAX_TEXT = 40000                  # characters that go to the model (llm.ATTACH_CHARS)
MAX_STREAM = 100 * 1024 * 1024    # a part read as a stream may be this big
MAX_COLUMNS = 50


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


def read_members(z: zipfile.ZipFile, names: list) -> list:
    """The named parts of a zip document as text. Nothing is read when they unpack to more than the limit (a zip bomb)."""
    if sum(z.getinfo(n).file_size for n in names) > MAX_UNPACKED:
        return []
    return [z.read(n).decode("utf-8", "replace") for n in names]


def numbered(z: zipfile.ZipFile, pattern: str) -> list:
    """Members like ppt/slides/slide2.xml, in the order of their numbers."""
    found = [(int(m.group(1) or 0), n) for n in z.namelist() if (m := re.fullmatch(pattern, n, re.I))]
    return [n for _, n in sorted(found)]


def strip_tags(markup: str) -> str:
    return html.unescape(re.sub(r"<[^>]*>", "", markup))


def markup_text(page: str) -> str:
    """html and svg: what a person would see, without scripts, styles and tags."""
    page = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>|<!--.*?-->", " ", page)
    page = re.sub(r"(?i)</(td|th)\b[^>]*>", " ", page)
    page = re.sub(r"(?i)<(br|/p|/div|/li|/tr|/h[1-6]|/title|/text|/desc)\b[^>]*>", "\n", page)
    return "\n".join(line.strip() for line in strip_tags(page).split("\n") if line.strip())


def office_text(xml: str) -> str:
    """docx, pptx, odt: paragraphs, line breaks and tabs stay, so that words and numbers are not glued together."""
    xml = re.sub(r"<(w:tab|w:br|text:tab|text:s|a:br)\b[^>]*/>|<text:line-break\b[^>]*/>",
                 lambda m: "\n" if "br" in m.group(0) else " ", xml)
    return strip_tags(re.sub(r"</(w:p|a:p|text:p|text:h)>", "\n", xml))


def tag(element) -> str:
    return element.tag.rsplit("}", 1)[-1]


def items(z: zipfile.ZipFile, name: str, wanted: str):
    """The elements `wanted` of one part, read as a stream: a huge sheet costs no more than what is taken from it."""
    if z.getinfo(name).file_size > MAX_STREAM:
        return
    with z.open(name) as part:
        for _, element in ElementTree.iterparse(part):
            if tag(element) == wanted:
                yield element
                element.clear()


def inner(element) -> str:
    """The text of the <t> parts, without the phonetic hints some programs add."""
    if tag(element) == "rPh":
        return ""
    return (element.text or "") if tag(element) == "t" else "".join(inner(child) for child in element)


def date_styles(z: zipfile.ZipFile, name: str) -> set:
    """Numbers of the cell styles that show a number as a date."""
    custom = {e.get("numFmtId") for e in items(z, name, "numFmt")
              if re.search(r"[dy]", re.sub(r'"[^"]*"|\[[^\]]*\]|\\.', "", e.get("formatCode") or ""), re.I)}
    dates = custom | {str(n) for n in (14, 15, 16, 17, 22)}
    for group in items_of(z, name, "cellXfs"):
        return {i for i, xf in enumerate(group) if xf.get("numFmtId") in dates}
    return set()


def items_of(z: zipfile.ZipFile, name: str, wanted: str):
    """Like items, but the element is given with its children (items clears nothing before it is handled)."""
    if z.getinfo(name).file_size > MAX_UNPACKED:
        return
    for element in ElementTree.fromstring(z.read(name)).iter():
        if tag(element) == wanted:
            yield element


def column(ref: str, after: int) -> int:
    """Column number of a cell like C3; the next one when the cell does not say."""
    letters = re.match(r"[A-Z]*", ref or "").group(0)
    number = 0
    for letter in letters:
        number = number * 26 + ord(letter) - 64
    return number or after + 1


def cell(element, strings: list, dates: set) -> str:
    kind = element.get("t")
    if kind == "inlineStr":
        return inner(element)
    value = next((child.text or "" for child in element if tag(child) == "v"), "")
    if kind == "s":
        return strings[int(value)] if value.isdigit() and int(value) < len(strings) else ""
    if not kind and value and int(element.get("s") or 0) in dates:
        try:
            return (date(1899, 12, 30) + timedelta(days=int(float(value)))).strftime("%d.%m.%Y")
        except (ValueError, OverflowError):
            pass
    return value


def xlsx_text(z: zipfile.ZipFile) -> str:
    """One line per row, the cells of every sheet. Empty cells between filled ones keep their place."""
    names = {n.lower(): n for n in z.namelist()}
    shared, styles = names.get("xl/sharedstrings.xml"), names.get("xl/styles.xml")
    strings = [inner(e) for e in items(z, shared, "si")] if shared else []
    dates = date_styles(z, styles) if styles else set()
    lines, size = [], 0
    for sheet in numbered(z, r"xl/worksheets/[a-z_]*?(\d*)\.xml"):
        for row in items(z, sheet, "row"):
            cells, last = {}, 0
            for element in row:
                if tag(element) == "c":
                    last = column(element.get("r"), last)
                    value = cell(element, strings, dates)
                    if value and last <= MAX_COLUMNS:
                        cells[last] = value
            if cells:
                lines.append(" | ".join(cells.get(i, "") for i in range(min(cells), max(cells) + 1)))
                size += len(lines[-1])
            if size > MAX_TEXT:
                return "\n".join(lines)
    return "\n".join(lines)


def extract(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in (".docx", ".pptx", ".xlsx", ".odt", ".ods", ".odp"):
        with zipfile.ZipFile(path) as z:
            if ext == ".xlsx":
                return clean(xlsx_text(z))
            if ext == ".pptx":
                return clean(office_text("".join(read_members(z, numbered(z, r"ppt/slides/slide(\d+)\.xml")))))
            name = "word/document.xml" if ext == ".docx" else "content.xml"
            return clean(office_text("".join(read_members(z, [name]))))
    if ext == ".pdf":
        from pypdf import PdfReader
        return clean("\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages[:15]))
    raw = path.read_bytes()
    bom = raw[:2] in (b"\xff\xfe", b"\xfe\xff")
    for encoding in ("utf-16",) if bom else ("utf-8-sig", "cp1251"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        return clean(markup_text(text) if ext in (".html", ".htm", ".svg") else text)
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
