"""Hard prefilter for orders, no LLM: age, budget, words that mean "not my work". Takes the settings as an argument."""
import re
import time

from .adapters import Order


def _stop_pattern(words: list[str]) -> re.Pattern | None:
    """The words as whole words ("1с" must not match inside another word)."""
    parts = [r"(?<!\w)" + re.escape(w.lower()) + r"(?!\w)" for w in words if w]
    return re.compile("|".join(parts)) if parts else None


def closed(expires, now: float | None = None) -> bool:
    """Bids are closed. The only test of "too late" (owner's rule): an order's age means nothing, because customers repost
    old orders. No known closing time = still open: an order the exchange dropped is caught by the run's liveness check."""
    now = time.time() if now is None else now
    return bool(expires) and now > expires


def skip_reason(order: Order, cfg: dict, now: float | None = None) -> str | None:
    """Why the order is not worth the LLM, or None when it goes on."""
    if closed(order.expires, now):
        return "сбор предложений закончился"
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


def _r500(value: float) -> int:
    return int(round(value / 500) * 500)


def quote(formula: tuple[int, int] | None, budget, market, cfg: dict) -> tuple[tuple[int, int] | None, str]:
    """The range to name to the customer, and a note for the card on how it was made.
    The formula range is the owner's price. A customer rarely pays it: when their budget or the usual market price
    (the model's guess) is below the formula, the range comes down toward it, never below floor_share of the formula.
    Both known: the higher one counts, so a placeholder budget of 500 does not drag the price down."""
    if not formula:
        return None, ""
    anchor = max(int(budget or 0), int(market or 0))
    if not anchor or anchor >= formula[0]:
        return formula, ""
    floor = _r500(formula[0] * cfg["floor_share"])
    low = min(max(floor, _r500(anchor)), formula[0])
    high = min(formula[0], max(_r500(anchor * 1.3), _r500(low * 1.3)))  # the market caps the top too: 1.5 mln by formula, ~800k real
    if high <= low:
        high = formula[1]
    money = lambda value: f"{int(value):,}".replace(",", " ")
    parts = ([f"бюджет заказчика {money(budget)} ₽"] if budget else []) + ([f"рынок ~{money(market)} ₽ (прикидка модели)"] if market else [])
    note = f"по ставке {money(formula[0])} - {money(formula[1])} ₽, уступка под {', '.join(parts)}"
    if low == floor and _r500(anchor) < floor:
        note += f", упёрлась в пол {int(cfg['floor_share'] * 100)}%"
    return (low, high), note
