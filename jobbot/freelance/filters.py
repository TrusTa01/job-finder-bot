"""Hard prefilter for orders, no LLM: age, budget, words that mean "not my work". Takes the settings as an argument."""
import re
import time

from .adapters import Order


def _stop_pattern(words: list[str]) -> re.Pattern | None:
    """The words as whole words ("1с" must not match inside another word)."""
    parts = [r"(?<!\w)" + re.escape(w.lower()) + r"(?!\w)" for w in words if w]
    return re.compile("|".join(parts)) if parts else None


def skip_reason(order: Order, cfg: dict, now: float | None = None) -> str | None:
    """Why the order is not worth the LLM, or None when it goes on."""
    now = time.time() if now is None else now
    if now - order.created > cfg["max_age_hours"] * 3600:
        return "старый заказ"
    if order.budget is not None and order.budget < cfg["min_budget_rub"]:
        return f"бюджет {order.budget} ₽ ниже минимума {cfg['min_budget_rub']} ₽"
    stop = _stop_pattern(cfg["stop_words"])
    hit = stop.search(f"{order.title} {order.text}".lower()) if stop else None
    return f"стоп-слово «{hit.group(0)}»" if hit else None


def price_range(kind: str, hours_min, hours_max, cfg: dict) -> tuple[int, int] | None:
    """The formula: hours, plus the markup, times the hourly rate of this kind of work. Rounded to 500 roubles.
    None when the kind has no rate or the model gave no hours (then no figure is made up)."""
    rate = cfg["rates_rub_per_hour"].get(kind)
    try:
        low, high = float(hours_min), float(hours_max)
    except (TypeError, ValueError):
        return None
    if not rate or low <= 0 or high < low:
        return None
    k = (1 + cfg["markup"]) * rate
    return int(round(low * k / 500) * 500), int(-(-high * k // 500) * 500)
