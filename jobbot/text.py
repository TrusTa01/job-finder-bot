"""Text layout that does not depend on the model or on the config (pure, so cards and tests can import it)."""
import re

_GREETING = re.compile(r"^(Здравствуйте!|[^\n!]{1,40}, здравствуйте!)[ \t]+(?=\S)", re.I)
_LINK_LINE = re.compile(r"^[^\n:]{1,25}:\s*https?://\S+$")  # "Портфолио: https://...", "Telegram: https://t.me/..."


def tidy_paragraphs(text: str) -> str:
    """The layout is the code's job, not the model's: the greeting on its own line and exactly one blank line between paragraphs,
    whether the text has single line breaks, double ones or none after the greeting. Lines like "Портфолио: https://..." that
    follow each other stay together as one block (the links under a letter)."""
    paragraphs: list[str] = []
    for line in (p.strip() for p in re.split(r"\n+", (text or "").strip())):
        if not line:
            continue
        if paragraphs and _LINK_LINE.match(line) and _LINK_LINE.match(paragraphs[-1].split("\n")[-1]):
            paragraphs[-1] += "\n" + line
        else:
            paragraphs.append(line)
    match = _GREETING.match(paragraphs[0]) if paragraphs else None
    if match:
        paragraphs[0:1] = [paragraphs[0][: match.end()].strip(), paragraphs[0][match.end():].strip()]
    return "\n\n".join(paragraphs)


def clip(text: str, limit: int) -> str:
    """Cut at a word boundary and say so with "…", instead of stopping in the middle of a word."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    cut = head if text[limit].isspace() or " " not in head else head.rsplit(None, 1)[0]  # a word that ends exactly at the limit stays
    return cut.rstrip(" ,;:-") + "…"
