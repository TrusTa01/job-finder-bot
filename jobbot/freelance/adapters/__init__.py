"""Exchange adapters. An adapter is a module with NAME, LABEL and fetch(cfg) -> list[Order].

To add an exchange: write a module here that returns Orders, add it to ADAPTERS, and list its name in `freelance.exchanges`
of config.yaml. fetch() raises AdapterError when the exchange could not be read at all (the run reports it once).
This package imports nothing from the rest of the bot, so an adapter can be tried on its own.
"""
from dataclasses import dataclass, field


class AdapterError(Exception):
    """The exchange could not be read: no answer, an error page, or a page whose structure changed."""


@dataclass
class Order:
    key: str            # <exchange>:<id>, unique across exchanges
    exchange: str
    title: str
    text: str
    url: str
    created: int        # unix time the customer published it
    customer: str = ""
    category: str = ""  # the exchange's own category id or name
    budget: int | None = None   # what the customer is ready to pay, roubles; None when not stated
    days: int | None = None     # the term the customer gave
    expires: int | None = None  # unix time the exchange stops taking bids (Kwork: date_expire); None when the exchange does not say
    files: list = field(default_factory=list)   # attachments: [{"name": ..., "size": bytes, "url": ...}]; the bot never opens them here
    price_cap: int | None = None  # the highest price the exchange's bid form accepts (Kwork: possiblePriceLimit); None when unknown
    offers: int | None = None     # bids already made on the order (Kwork: kwork_count)


def adapters() -> dict:
    """name -> adapter module. Imported here, not at the top, so importing this package stays cheap."""
    from . import kwork
    return {kwork.NAME: kwork}
