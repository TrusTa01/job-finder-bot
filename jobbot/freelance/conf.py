"""Freelance settings: the `freelance:` block of config.yaml over built-in defaults, the on/off switches (/freelance)
and the freelance profile (data/freelance_profile.txt, separate from the job-search profile)."""
from .. import store
from ..filters import CFG
from ..outreach.conf import _merge
from ..settings import DATA_DIR

PROFILE_PATH = DATA_DIR / "freelance_profile.txt"  # personal, gitignored: services, rates, cases, what not to say

DEFAULTS = {
    "enabled": False,
    "exchanges": ["kwork"],                # exchanges to watch; each has its own switch in /freelance
    "kwork": {"categories": [39, 41]},     # settings of one exchange live in its own block. Kwork project categories: 39 mobile apps, 41 scripts, bots and mini apps (37 site creation, 38 site fixes and setup)
    "max_cards_per_day": 20,               # cards per rolling 24 hours; changed in the chat with /limit_orders
    "min_budget_rub": 0,                   # 0 = any budget: on Kwork it is often a placeholder. Set a number to skip orders below it
    "later_hours": 3,                      # a card snoozed with "Позже" comes back after this long
    "max_llm_per_run": 8,                  # orders sent to the LLM in one pass
    "stop_words": ["1с", "bitrix", "битрикс", "wordpress", "вордпресс", "opencart", "tilda", "тильда", "unity", "unreal",
                   "курсовая", "курсовую", "дипломная работа", "дипломную работу", "лабораторная", "реферат"],
    "rates_rub_per_hour": {"mobile": 1500, "web": 1000, "bot": 800},   # the formula: hours + 30%, times the rate
    "markup": 0.3,
    "floor_share": 0.6,                    # how far the price may come down toward the customer's budget or the market: 0.6 = not below 60% of the formula
    "hours_per_day": 4,                    # hours of work a day on one order: turns the estimate into the term for the bid form
    "form_days": [1, 2, 3, 4, 5, 6, 7, 10, 14, 21, 30, 45, 60, 75, 90],   # the terms the Kwork bid form offers (availableDurations)
    "lookup_providers": ["serper", "yandex", "ddg"],   # web search for the service an order names (has it an API, how payment works); the first one with a key that answers wins
    "lookup_queries": 2,                  # search queries per order at most; 0 turns the search off
    "basic_min_rub": 1000,                # a budget below the range gets a basic package at that budget; below this sum it is a placeholder (Kwork shows 500) and gets none
}


def cfg() -> dict:
    return _merge(DEFAULTS, CFG.get("freelance"))


def enabled(db) -> bool:
    """/freelance_on and /freelance_off (kept in meta) win over the config value."""
    override = store.get_meta(db, "freelance_enabled", "")
    return override == "1" if override else bool(cfg()["enabled"])


def set_enabled(db, on: bool) -> None:
    store.set_meta(db, "freelance_enabled", "1" if on else "0")


def exchange_on(db, name: str) -> bool:
    """One exchange: the switch from the /freelance window, else whether config lists it."""
    override = store.get_meta(db, f"freelance_ex_{name}", "")
    return override == "1" if override else name in cfg()["exchanges"]


def set_exchange(db, name: str, on: bool) -> None:
    store.set_meta(db, f"freelance_ex_{name}", "1" if on else "0")


def load_profile() -> str | None:
    return PROFILE_PATH.read_text(encoding="utf-8") if PROFILE_PATH.exists() else None
