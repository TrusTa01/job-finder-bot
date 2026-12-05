"""Limits the user changes from the chat (/limits, /limit_cards, /limit_hidden, /limit_budget).

A value set in the chat is kept in meta and wins over config.yaml, which stays the default until the first change.
"""
from . import store
from .filters import CFG

# limit name -> the meta key that keeps the value set in the chat
KEYS = {"cards": "limit_cards", "hidden": "limit_hidden", "budget": "limit_budget", "queue": "limit_queue", "orders": "limit_orders"}
QUEUE_DAYS = 14  # by default the queue holds this many days of cards


def _chat_value(db, name: str):
    raw = store.get_meta(db, KEYS[name], "")
    try:
        return (float(raw) if name == "budget" else int(raw)) if raw else None
    except ValueError:
        return None  # a damaged value must not stop a pass: the config value applies


def cards_per_day(db) -> int:
    """Vacancy cards per rolling 24 hours; 0 = no cap."""
    value = _chat_value(db, "cards")
    return value if value is not None else int(CFG["limits"].get("max_cards_per_day") or 0)


def hidden_per_day(db) -> int:
    """New hidden-market cards per rolling 24 hours."""
    value = _chat_value(db, "hidden")
    if value is not None:
        return value
    from .outreach import conf  # not at import time: conf imports the same modules
    return int(conf.cfg()["max_new_per_day"])


def orders_per_day(db) -> int:
    """Freelance order cards per rolling 24 hours."""
    value = _chat_value(db, "orders")
    if value is not None:
        return value
    from .freelance import conf  # not at import time: conf imports the same modules
    return int(conf.cfg()["max_cards_per_day"])


def queue_max(db) -> int:
    """How many found companies may wait for a card: the search and the page triage pause when the queue is this long."""
    value = _chat_value(db, "queue")
    return value if value is not None else max(20, hidden_per_day(db) * QUEUE_DAYS)


def budget_usd(db) -> float:
    """LLM spending per rolling 24 hours, in US dollars."""
    value = _chat_value(db, "budget")
    return value if value is not None else float(CFG["limits"].get("daily_llm_budget_usd", 0.5))


def set_limit(db, name: str, text: str) -> str | None:
    """Apply the user's text to one limit. Returns an error message, or None when the limit was changed."""
    word = text.strip().lower().replace(",", ".")
    if name == "cards" and word in ("off", "нет", "выкл", "0"):
        store.set_meta(db, KEYS[name], "0")
        return None
    try:
        number = float(word)
    except ValueError:
        return "Нужно число."
    if name == "budget":
        if not 0.1 <= number <= 20:
            return "Расход на ИИ: от 0.1 до 20 долларов в сутки."
        store.set_meta(db, KEYS[name], f"{number:g}")
        return None
    top = 2000 if name == "queue" else 200
    if number != int(number) or not 1 <= number <= top:
        return f"Нужно целое число от 1 до {top}."
    store.set_meta(db, KEYS[name], str(int(number)))
    return None
