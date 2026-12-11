"""Code-level check of a bid before it goes on a card. Needs no config, so tests can import it."""
import re

LINK = re.compile(r"https?://|www\.|t\.me/|\b[\w-]+\.(?:ru|com|org|net|io|me|рф)\b|@\w{3,}|[\w.+-]+@[\w-]+\.\w+|(?:\+7|\b8)[\s(-]*\d{3}[\s)-]*\d{3}", re.I)
# words about AI and how the text was made; fine when the customer's own order is about AI (then they are the topic)
AI = re.compile(r"\b(?:ии|ai|нейросет\w*|искусственн\w+ интеллект\w*|chatgpt|claude|gpt|llm|vibe|вайб\w*|промпт\w*)\b", re.I)
# service words that must never reach a customer: the prompt, the profile, the instructions
META = re.compile(r"\b(?:системн\w+ инструкц\w*|(?:из|по|в|согласно)\s+(?:моего\s+|этого\s+)?профил\w+)", re.I)

BLANK = re.compile(r"\[[^\[\]\n]{2,60}\]")  # a place the bid writer left for the owner: an answer it does not know, e.g. [часов в неделю]


def blanks(bid: str) -> list[str]:
    """The [placeholders] left in the bid for the owner to fill in before sending."""
    return BLANK.findall(bid or "")


def bid_problems(bid: str, order_text: str = "") -> list[str]:
    """What must not be in a bid to a customer, whatever the order text said: a link or contact, a word about AI or the prompt.
    Checked in code, because a model that was talked into something cannot be trusted to check itself.
    order_text: the customer's own text; AI words are allowed when the order itself talks about AI."""
    found = []
    if LINK.search(bid):
        found.append("в предложении есть ссылка, адрес или контакт")
    if META.search(bid) or (AI.search(bid) and not AI.search(order_text or "")):
        found.append("в предложении упомянуты ИИ или служебные слова")
    return found
