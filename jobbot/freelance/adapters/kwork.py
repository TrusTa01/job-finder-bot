"""Kwork project exchange (kwork.ru/projects). The list is public: no login, and nothing is ever sent to Kwork.

The page carries its data as `window.stateData = {...}`; the orders are in wantsListData.pagination.data. One request per
category returns the 12 newest orders of it, which is enough for a pass every few minutes.
"""
import html
import json
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from . import AdapterError, Order

NAME, LABEL = "kwork", "Kwork"
URL = "https://kwork.ru/projects"
ORDER_URL = "https://kwork.ru/projects/{id}/view"
MAX_ORDERS = 12 * 5  # what fetch() can see of one category: 12 orders a page, MAX_PAGES pages
MAX_PAGES = 5  # a category has 12 orders per page; more than this means the category is far too broad for the filter anyway
MSK = timezone(timedelta(hours=3))  # Kwork shows Moscow time
STATE = re.compile(r"window\.stateData\s*=\s*")
TAGS = re.compile(r"<[^>]+>")


def _text(raw) -> str:
    """The order text comes with HTML entities (&laquo;) and sometimes tags: plain text, single blank lines."""
    text = html.unescape(TAGS.sub(" ", str(raw or "").replace("<br>", chr(10)).replace("<br/>", chr(10))))
    return re.sub(r"\n{3,}", chr(10) * 2, text).strip()


def _int(value) -> int | None:
    try:
        number = int(float(value))
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _created(raw) -> int:
    try:
        return int(datetime.strptime(str(raw), "%Y-%m-%d %H:%M:%S").replace(tzinfo=MSK).timestamp())
    except ValueError:
        return int(time.time())  # an unreadable date counts as "just now": the order is shown, not hidden


def _stamp(raw) -> int | None:
    try:
        return int(datetime.strptime(str(raw), "%Y-%m-%d %H:%M:%S").replace(tzinfo=MSK).timestamp())
    except ValueError:
        return None


def parse(page: str) -> list[Order]:
    """Orders from the HTML of one projects page. Raises AdapterError when the page has no order list
    (the layout changed or an error page came back), so that is not mistaken for "no new orders"."""
    return parse_page(page)[0]


def _files(raw) -> list[dict]:
    """The customer's attachments: name, size and link. Links must stay on kwork.ru."""
    found = []
    for f in raw if isinstance(raw, list) else []:
        if isinstance(f, dict) and str(f.get("url") or "").startswith("https://kwork.ru/files/"):
            found.append({"name": _text(f.get("fname")) or "file", "size": _int(f.get("size")) or 0, "url": f["url"]})
    return found


def parse_page(page: str) -> tuple[list[Order], int]:
    """(orders of this page, number of pages). The list is NOT sorted by date: a fresh order can sit on page 2 behind
    old ones, so every page has to be read (checked on the live site, December 2026)."""
    match = STATE.search(page)
    if not match:
        raise AdapterError("в странице нет данных заказов (window.stateData)")
    try:
        state, _ = json.JSONDecoder().raw_decode(page[match.end():])
        paging = state["wantsListData"]["pagination"]
        rows = paging["data"]
        last_page = int(paging.get("last_page") or 1)
    except (ValueError, KeyError, TypeError):
        raise AdapterError("список заказов в странице не найден: возможно, Kwork изменил страницу") from None
    orders = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("id") or row.get("status") not in (None, "active"):
            continue
        user = row.get("user") if isinstance(row.get("user"), dict) else {}
        orders.append(Order(
            key=f"{NAME}:{row['id']}",
            exchange=NAME,
            title=_text(row.get("name")),
            text=_text(row.get("description")),
            url=ORDER_URL.format(id=row["id"]),
            # date_active = when the customer last put it on the exchange; date_create can be months older (reposted orders)
            created=_created(row.get("date_active") or row.get("date_create")),
            customer=str(user.get("username") or ""),
            category=str(row.get("category_id") or ""),
            budget=_int(row.get("priceLimit")),
            # no `days`: max_days is 10 on every order (checked December 2026), it is not a term the customer chose
            expires=_stamp(row.get("date_expire")),
            files=_files(row.get("files")),
            price_cap=_int(row.get("possiblePriceLimit")),  # the form refuses a higher price: 3x the budget, or the budget itself when the customer does not allow more
            offers=_int(row.get("kwork_count")),
        ))
    return orders, last_page


def _get(category, page: int) -> tuple[list[Order], int]:
    r = requests.get(URL, params={"c": category, "page": page}, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    if r.status_code != 200:
        raise AdapterError(f"HTTP {r.status_code}")
    return parse_page(r.text)


def fetch(cfg: dict) -> list[Order]:
    """All open orders of every category in cfg["kwork"]["categories"] (every page, at most MAX_PAGES), without repeats, newest first."""
    found: dict[str, Order] = {}
    errors = []
    for category in cfg["kwork"]["categories"]:
        try:
            page, last = 1, 1
            while page <= min(last, MAX_PAGES):
                orders, last = _get(category, page)
                for order in orders:
                    found.setdefault(order.key, order)
                page += 1
                time.sleep(1)  # polite: one request a second at most
        except (requests.RequestException, AdapterError) as e:
            errors.append(f"{category}: {e if isinstance(e, AdapterError) else type(e).__name__}")
    if errors and len(errors) == len(cfg["kwork"]["categories"]):
        raise AdapterError("; ".join(errors))
    return sorted(found.values(), key=lambda o: o.created, reverse=True)
