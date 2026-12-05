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


def collect(db, cfg: dict) -> dict:
    """New orders of every switched-on exchange: stored as `new`, or as `filtered` with the reason."""
    out = {"new": 0, "filtered": 0, "failed": 0}
    known = orders.known_keys(db)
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
        for order in fresh:
            if order.key in known:
                continue
            known.add(order.key)
            reason = filters.skip_reason(order, cfg)
            orders.add(db, order, "filtered" if reason else "new", reason or "")
            out["filtered" if reason else "new"] += 1
    return out


def _number(value) -> float:
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return 0.0


def _text_list(value) -> str:
    return "; ".join(str(x).strip() for x in value[:4] if isinstance(x, str) and x.strip()) if isinstance(value, list) else ""


def _estimate(price, hidden: str, question: str) -> str:
    """The figures for the bid writer, worked out here so the model never invents them."""
    money = lambda value: f"{value:,}".replace(",", " ")
    lines = [f"Вилка цены: от {money(price[0])} до {money(price[1])} рублей." if price else "Вилки цены нет: цену не называй.",
             "Срок: конкретных дат не называй, срок уточнится после ответа заказчика."]
    if hidden:
        lines.append(f"Не входит в вилку, можно обсудить отдельно: {hidden}.")
    lines.append(f"Вопрос заказчику: {question or 'придумай сам, один, по существу задачи'}")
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


def screen_new(db, profile: str, cfg: dict) -> dict:
    """Screen `new` orders (newest first) and write the bid for those that fit. Stops at the budget or when the model is down."""
    out = {"screened": 0, "drafted": 0, "skipped": 0}
    budget = limits.budget_usd(db)
    for row in orders.waiting(db, "new")[: int(cfg["max_llm_per_run"])]:
        if time.time() - row["created"] > cfg["max_age_hours"] * 3600:
            orders.update(db, row["id"], status="expired")  # waited too long (the model or the budget was out)
            continue
        if store.spend_last_day(db) >= budget:
            break
        order = dict(row)
        try:
            _read_files(db, row, order)
            verdict, usage = llm.screen_order(profile, order)
            store.log_usage(db, *usage)
            out["screened"] += 1
            reason = " ".join(str(verdict.get("reason") or "").split())[:300]
            if verdict.get("fit") not in ("yes", "maybe"):
                orders.update(db, row["id"], status="skipped", fit="no", reason=reason)
                out["skipped"] += 1
                continue
            kind = verdict.get("kind") if verdict.get("kind") in KINDS else "other"
            low, high = _number(verdict.get("hours_min")), _number(verdict.get("hours_max"))
            price = filters.price_range(kind, low, high, cfg)
            hidden, question = _text_list(verdict.get("hidden")), " ".join(str(verdict.get("question") or "").split())
            bid, usage = llm.write_bid(profile, order, _estimate(price, hidden, question))
            store.log_usage(db, *usage)
        except RuntimeError:
            break  # the model is down: the order stays `new` and is tried again next pass
        flags = []
        if llm.suspicious(row["text"]) or llm.suspicious(order.get("attach_text") or ""):
            flags.append("в тексте заказа есть фраза, обращённая к ИИ; бот её не выполнял")
        check = " ".join(str(verdict.get("check") or "").split())[:200].rstrip(". ")
        if check:
            flags.append(f"заказчик просит в отклике: {check}. Это проверка внимательности, впиши сам, бот этого не делал")
        flags += [problem + ": уберите это перед отправкой" for problem in guard.bid_problems(bid, f"{row['title']} {row['text']}")]
        flag = ". ".join(flags)
        if not bid:  # an empty answer would be asked for again every pass until the order expires: end it here
            orders.update(db, row["id"], status="skipped", fit=verdict["fit"], reason="модель не написала предложение")
            out["skipped"] += 1
            continue
        orders.update(db, row["id"], status="drafted", fit=verdict["fit"], kind=kind, reason=reason, question=question, hidden=hidden,
                      flag=flag, hours_min=low, hours_max=high, price_min=price[0] if price else None, price_max=price[1] if price else None, bid=bid)
        out["drafted"] += 1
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
        if time.time() - row["created"] > 2 * cfg["max_age_hours"] * 3600:
            orders.update(db, row["id"], status="expired")  # the cap held it back until it went stale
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
