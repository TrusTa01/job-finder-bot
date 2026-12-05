"""Limits the user changes from the chat (/limits, /limit_cards, /limit_hidden, /limit_budget).

A value set in the chat is kept in meta and wins over config.yaml; "reset" removes it and the config value applies again.
"""
from . import store
from .filters import CFG

# limit name -> the meta key that keeps the value set in the chat
KEYS = {"cards": "limit_cards", "hidden": "limit_hidden", "budget": "limit_budget"}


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


def budget_usd(db) -> float:
    """LLM spending per rolling 24 hours, in US dollars."""
    value = _chat_value(db, "budget")
    return value if value is not None else float(CFG["limits"].get("daily_llm_budget_usd", 0.5))


def is_from_chat(db, name: str) -> bool:
    return _chat_value(db, name) is not None


def set_limit(db, name: str, text: str) -> str | None:
    """Apply the user's text to one limit. Returns an error message, or None when the limit was changed."""
    word = text.strip().lower().replace(",", ".")
    if word in ("reset", "сброс", "config"):
        store.set_meta(db, KEYS[name], "")
        return None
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
    if number != int(number) or not 1 <= number <= 200:
        return "Нужно целое число от 1 до 200."
    store.set_meta(db, KEYS[name], str(int(number)))
    return None
