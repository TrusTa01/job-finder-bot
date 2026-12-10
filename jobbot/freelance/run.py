"""One freelance pass: read the exchanges, drop what does not fit by hand-made rules, screen the rest with the LLM,
write a draft bid and send a card to Telegram. Separate from the vacancy pass and the hidden market, with its own cron line.
Does nothing while the section is off (/freelance_off) or the whole bot is stopped (/stop).
Usage: python -m jobbot.freelance.run [--no-notify]
"""
import argparse
import json
import sys
import time

from .. import alerts, limits, llm, notify, store
from . import attachments, conf, filters, guard, orders
from .adapters import AdapterError, adapters

KINDS = ("mobile", "bot", "web", "other")


DATE_REASONS = ("старый заказ", "сбор предложений закончился")  # skipped for the date only: a repost can bring them back


def _refresh(db, row, order, cfg: dict) -> None:
    """An order we already know is on the exchange again: take its current closing time, and revive it if it was skipped
    only because bids were closed (the customer reposted it)."""
    if row["expires"] != order.expires:
        orders.update(db, row["id"], expires=order.expires, created=order.created)
    if row["status"] == "filtered" and row["reason"] in DATE_REASONS and not filters.skip_reason(order, cfg):
        orders.update(db, row["id"], status="new", reason="", text=order.text, expires=order.expires, created=order.created,
                      files=json.dumps(order.files, ensure_ascii=False) if order.files else "")


def _drop_gone(db, name: str, adapter, fresh, rows: dict, seen: set) -> int:
    """Orders still waiting for us (new, drafted, snoozed) that the exchange no longer lists: bids closed or the customer
    took it down, so they expire. Only categories read in full count: a category that failed, or is longer than the adapter
    can read, would make live orders look gone."""
    size = {}
    for order in fresh:
        size[order.category] = size.get(order.category, 0) + 1
    limit = getattr(adapter, "MAX_ORDERS", None)
    complete = {c for c, n in size.items() if limit is None or n < limit}
    gone = 0
    for row in rows.values():
        if row["key"].startswith(name + ":") and row["status"] in ("new", "drafted", "later") and row["category"] in complete and row["key"] not in seen:
            orders.update(db, row["id"], status="expired")
            gone += 1
    return gone


def collect(db, cfg: dict) -> dict:
    """New orders of every switched-on exchange: stored as `new`, or as `filtered` with the reason. Known orders are
    refreshed, and ones that left the exchange expire."""
    out = {"new": 0, "filtered": 0, "failed": 0, "gone": 0}
    rows = {r["key"]: r for r in db.execute("SELECT id, key, status, reason, expires, category FROM orders")}
    known = set(rows)
    for name, adapter in adapters().items():
        if not conf.exchange_on(db, name):
            continue
        try:
            fresh = adapter.fetch(cfg)
        except AdapterError as e:
            out["failed"] += 1
            alerts.problem(db, f"freelance_{name}", f"биржа {adapter.LABEL} не читается ({e}). Заказы оттуда не приходят, пока это не исправят.")
            continue
        alerts.recovered(db, f"freelance_{name}", f"биржа {adapter.LABEL} снова читается.")
        seen = {o.key for o in fresh}
        for order in fresh:
            if order.key in known:
                if order.key in rows:
                    _refresh(db, rows[order.key], order, cfg)
                continue
            known.add(order.key)
            reason = filters.skip_reason(order, cfg)
            orders.add(db, order, "filtered" if reason else "new", reason or "")
            out["filtered" if reason else "new"] += 1
        out["gone"] += _drop_gone(db, name, adapter, fresh, rows, seen)
    return out


def _number(value) -> float:
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _text_list(value) -> str:
    return "; ".join(str(x).strip() for x in value[:4] if isinstance(x, str) and x.strip()) if isinstance(value, list) else ""


def _questions(verdict: dict) -> str:
    """The questions to the customer, one per line (at most 5). Takes the old single `question` too."""
    items = verdict.get("questions")
    if not isinstance(items, list):
        items = [verdict.get("question")]
    clean = [" ".join(str(x).split()) for x in items if isinstance(x, str) and x.strip()]
    return chr(10).join(clean[:5])


def _first_stage(kind: str, verdict: dict, price, budget, cfg: dict):
    """A cut-down first version for a customer whose stated budget is below the range: (what it holds, its price) or None.
    Its price is the formula for its hours, brought down toward the budget but not below floor_share of that formula:
    the model never invents it."""
    if not price or not budget or budget >= price[0]:
        return None
    core = " ".join(str(verdict.get("core") or "").split())[:200]
    hours = _number(verdict.get("core_hours"))
    stage = filters.price_range(kind, hours, hours, cfg) if core else None
    if not stage:
        return None
    cost = min(stage[1], max(filters._r500(stage[1] * cfg["floor_share"]), filters._r500(budget)))
    return (core, cost) if cost < price[0] else None


def _estimate(price, hidden: str, question: str, budget=None, stage=None) -> str:
    """The figures for the bid writer, worked out here so the model never invents them."""
    money = lambda value: f"{value:,}".replace(",", " ")
    lines = [f"Вилка цены: от {money(price[0])} до {money(price[1])} рублей." if price else "Вилки цены нет: цену не называй.",
             "Срок: конкретных дат не называй, срок уточнится после ответа заказчика."]
    if stage:
        lines.append(f"Бюджет заказчика {money(budget)} рублей, ниже вилки. Первый этап: {stage[0]}; цена первого этапа {money(stage[1])} рублей.")
    if hidden:
        lines.append(f"Не входит в вилку, можно обсудить отдельно: {hidden}.")
    if question:
        lines.append("Вопросы заказчику:" + "".join(f"{chr(10)}{i}. {q}" for i, q in enumerate(question.split(chr(10)), 1)))
    else:
        lines.append("Вопросы заказчику: придумай сам, по существу задачи.")
    return chr(10).join(lines)


def _read_files(db, row, order: dict) -> None:
    """The customer's files, once per order: download, virus scan, text. The result goes into `order` for the model."""
    if not row["files"] or row["attach_note"] is not None:
        order["attach_note"], order["attach_text"] = row["attach_note"], row["attach_text"]
        return
    try:
        note, text = attachments.process(json.loads(row["files"]))
    except attachments.LoginNeeded:
        alerts.problem(db, "freelance_login", "Kwork не пускает бота скачивать файлы заказов (cookie не работает или истекла). Заказы приходят без файлов, пока её не обновят.")
        note, text = "не скачаны (бот не вошёл в Kwork)", ""
    else:
        alerts.recovered(db, "freelance_login", "вход в Kwork для скачивания файлов снова работает.")
    orders.update(db, row["id"], attach_note=note, attach_text=text)
    order["attach_note"], order["attach_text"] = note, text


def draft_order(db, row, profile: str, cfg: dict) -> dict:
    """Screen one order and write its bid. Returns the fields to store: status `drafted` with the bid, or `skipped` with
    the reason. Raises RuntimeError when the model is down (nothing is stored then)."""
    order = dict(row)
    _read_files(db, row, order)
    verdict, usage = llm.screen_order(profile, order)
    store.log_usage(db, *usage)
    reason = " ".join(str(verdict.get("reason") or "").split())[:300]
    if verdict.get("fit") not in ("yes", "maybe"):
        return {"status": "skipped", "fit": "no", "reason": reason}
    kind = verdict.get("kind") if verdict.get("kind") in KINDS else "other"
    low, high = _number(verdict.get("hours_min")), _number(verdict.get("hours_max"))
    price, price_note = filters.quote(filters.price_range(kind, low, high, cfg), row["budget"], int(_number(verdict.get("market_rub"))), cfg)
    hidden, question = _text_list(verdict.get("hidden")), _questions(verdict)
    stage = _first_stage(kind, verdict, price, row["budget"], cfg)
    bid, usage = llm.write_bid(profile, order, _estimate(price, hidden, question, row["budget"], stage))
    store.log_usage(db, *usage)
    if not bid:  # an empty answer would be asked for again every pass until the order expires: end it here
        return {"status": "skipped", "fit": verdict["fit"], "reason": "модель не написала предложение"}
    flags = []
    if llm.suspicious(row["text"]) or llm.suspicious(order.get("attach_text") or ""):
        flags.append("в тексте заказа есть фраза, обращённая к ИИ; бот её не выполнял")
    check = " ".join(str(verdict.get("check") or "").split())[:200].rstrip(". ")
    if check:
        flags.append(f"заказчик просит в отклике: {check}. Это проверка внимательности, впиши сам, бот этого не делал")
    flags += [problem + ": уберите это перед отправкой" for problem in guard.bid_problems(bid, f"{row['title']} {row['text']} {order.get('attach_text') or ''}")]
    return {"status": "drafted", "fit": verdict["fit"], "kind": kind, "reason": reason, "question": question, "hidden": hidden,
            "flag": ". ".join(flags), "hours_min": low, "hours_max": high, "price_min": price[0] if price else None,
            "price_max": price[1] if price else None, "price_note": price_note, "bid": bid}


def screen_new(db, profile: str, cfg: dict) -> dict:
    """Screen `new` orders (newest first) and write the bid for those that fit. Stops at the budget or when the model is down."""
    out = {"screened": 0, "drafted": 0, "skipped": 0}
    budget = limits.budget_usd(db)
    for row in orders.waiting(db, "new")[: int(cfg["max_llm_per_run"])]:
        if filters.closed(row["expires"]):
            orders.update(db, row["id"], status="expired")  # waited too long (the model or the budget was out)
            continue
        if store.spend_last_day(db) >= budget:
            break
        try:
            fields = draft_order(db, row, profile, cfg)
        except RuntimeError:
            break  # the model is down: the order stays `new` and is tried again next pass
        out["screened"] += 1
        orders.update(db, row["id"], **fields)
        out[fields["status"]] += 1
    return out


def send_cards(db, cfg: dict) -> dict:
    """Cards of drafted orders, at most `limit_orders` in 24 hours; snoozed ones come back on top of that."""
    out = {"sent": 0, "returned": 0}
    for row in orders.due_later(db):
        message_id = notify.send_card(notify.format_order(row, returned=True), markup=notify.order_markup(row["id"], row["url"]), parse_mode="HTML")
        if message_id is None:
            return out
        orders.mark_notified(db, row["id"], message_id)
        out["returned"] += 1
    room = limits.orders_per_day(db) - orders.cards_last_day(db)
    for row in orders.waiting(db, "drafted"):
        if filters.closed(row["expires"]):
            orders.update(db, row["id"], status="expired")  # the cap held it back until bids closed
            continue
        if room <= 0:
            break
        message_id = notify.send_card(notify.format_order(row), markup=notify.order_markup(row["id"], row["url"]), parse_mode="HTML")
        if message_id is None:
            break  # Telegram is unreachable: the draft stays and goes out next pass
        orders.mark_notified(db, row["id"], message_id)
        out["sent"] += 1
        room -= 1
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-notify", action="store_true", help="store orders and drafts but do not send to Telegram")
    args = ap.parse_args()
    alerts.enabled = not args.no_notify
    db = store.connect()
    if not conf.enabled(db):
        print("freelance is off: /freelance_on in the chat or freelance.enabled in config.yaml")
        return
    if store.get_meta(db, "paused", "0") == "1":
        print("paused: send /start in the chat to resume")
        return
    profile = conf.load_profile()
    if not profile:
        alerts.problem(db, "freelance_profile", "раздел заказов включён, но нет файла data/freelance_profile.txt: без него бот не может отбирать заказы и писать предложения.")
        raise SystemExit("data/freelance_profile.txt not found: write the freelance profile there first")
    alerts.recovered(db, "freelance_profile", "профиль для заказов найден.")
    cfg = conf.cfg()
    found = collect(db, cfg)
    screened = screen_new(db, profile, cfg)
    cards = {"sent": 0, "returned": 0} if args.no_notify else send_cards(db, cfg)
    print({"found": found, "screened": screened, "cards": cards, "funnel": orders.funnel(db)}, f"| total LLM spend: ${store.total_cost(db):.4f}")


def cli() -> None:
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 - last line of defence: report without the exception text and re-raise for the log
        alerts.enabled = "--no-notify" not in sys.argv
        try:
            alerts.problem(store.connect(), "freelance_crash", f"проход раздела заказов упал: {type(e).__name__}. Подробности в data/freelance.log на сервере.")
        finally:
            raise


if __name__ == "__main__":
    cli()
