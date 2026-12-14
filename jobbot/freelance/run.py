"""One freelance pass: read the exchanges, drop what does not fit by hand-made rules, screen the rest with the LLM,
write a draft bid and send a card to Telegram. Separate from the vacancy pass and the hidden market, with its own cron line.
Does nothing while the section is off (/freelance_off) or the whole bot is stopped (/stop).
Usage: python -m jobbot.freelance.run [--no-notify]
"""
import argparse
import json
import math
import sys
import time

from urllib.parse import urlparse

from .. import alerts, limits, llm, notify, snoozed, store
from ..outreach import search as web_search
from . import attachments, conf, filters, guard, orders
from .adapters import AdapterError, adapters

KINDS = ("mobile", "bot", "web", "other")
# what a customer may ask to state in the bid, as a closed set: the screen names the keys, the bid writer gets only this
# text from the code, never the customer's own words, so a request hidden in the order cannot slip through here
ASKS = {
    "availability": "сколько времени в неделю вы готовы уделять работе",
    "pay": "сколько вы хотите по оплате",
    "experience": "какой у вас опыт в такой работе",
    "education": "какое у вас образование",
    "portfolio": "примеры ваших работ",
    "stack": "какими инструментами и технологиями вы работаете",
    "term": "за какой срок вы сделаете работу",
}


DATE_REASONS = ("старый заказ", "сбор предложений закончился")  # skipped for the date only: a repost can bring them back


def _refresh(db, row, order, cfg: dict) -> None:
    """An order we already know is on the exchange again: take its current closing time, and revive it if it was skipped
    only because bids were closed (the customer reposted it)."""
    if row["expires"] != order.expires:
        orders.update(db, row["id"], expires=order.expires, created=order.created)
    if (row["offers"], row["price_cap"]) != (order.offers, order.price_cap):  # bids keep coming in; the cap moves with the budget
        orders.update(db, row["id"], offers=order.offers, price_cap=order.price_cap)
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
    rows = {r["key"]: r for r in db.execute("SELECT id, key, status, reason, expires, category, offers, price_cap FROM orders")}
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


BASIC_WHOLE = "задача в том объёме, как она описана в заказе, без дополнительных пунктов"


def _asks(verdict: dict) -> list[str]:
    """The keys of ASKS the customer wants answered in the bid, in their order, unknown ones dropped."""
    items = verdict.get("asks")
    return list(dict.fromkeys(x for x in items if x in ASKS)) if isinstance(items, list) else []


def _lookup(verdict: dict, cfg: dict) -> str:
    """What the web says about the outside service the order names (its API, how paying works), so the bid states facts
    instead of guessing "if it has no official API". The screen gives the queries. "" when there was nothing to look up or
    no search worked; a search that ran and found nothing says so, and the bid then says it found no open information."""
    raw = verdict.get("lookup")
    queries = list(dict.fromkeys(" ".join(q.split())[:120] for q in raw if isinstance(q, str) and q.strip())) if isinstance(raw, list) else []
    queries = queries[:max(int(cfg.get("lookup_queries", 2)), 0)]
    if not queries:
        return ""
    try:
        found, used = web_search.search([(q, 0) for q in queries], cfg["lookup_providers"], "sync")
    except Exception as e:  # a search that is down must not cost the bid
        print(f"freelance lookup failed: {type(e).__name__}")
        return ""
    if not used:
        return ""
    lines = []
    for q in queries:
        hits = [h for h in found.get((q, 0)) or [] if h.get("title") or h.get("snippet")][:5]
        if hits:
            lines.append(f"Запрос: {q}")
            lines += [f"- {urlparse(h['url']).netloc.removeprefix('www.')}: {' '.join((h.get('title') or '').split())}. "
                      f"{' '.join((h.get('snippet') or '').split())[:300]}".rstrip() for h in hits]
    return chr(10).join(lines) or "Искал: " + "; ".join(queries) + ". Ничего по делу не нашлось."


def _first_stage(kind: str, verdict: dict, price, budget, cfg: dict):
    """The basic package for a customer whose stated budget is below the range: (what it holds, its price) or None.
    While there are no reviews yet, orders are taken at the customer's own budget: the basic package costs exactly that
    budget and holds the cut-down first version (or the order as described when there is nothing to cut), and the full
    range is offered next to it. A budget below basic_min_rub is a placeholder (Kwork shows 500) and gets no package."""
    if not price or not budget or budget >= price[0] or budget < cfg.get("basic_min_rub", 1000):
        return None
    core = " ".join(str(verdict.get("core") or "").split())[:200]
    return (core or BASIC_WHOLE, int(budget))


def _form(price, stage, cap, hours: float, stage_hours: float, customer_days, cfg: dict) -> tuple:
    """What to type into the exchange's bid form, which takes one price and one term from its own list:
    (price, days, note). The price is the basic package (the customer's budget) or the bottom of the range, never above
    what the form accepts; the term is the hours of that package at hours_per_day, rounded up to the next term the form offers."""
    if stage:
        target, note, need = stage[1], "базовый пакет за бюджет заказчика", stage_hours or hours
    elif price:
        target, note, need = price[0], "нижняя граница вилки", hours
    else:
        return None, None, ""
    if cap and target > cap:
        cap_text = f"{cap:,}".replace(",", " ")
        target, note = cap, f"биржа не даёт поставить больше {cap_text} ₽, полную цену обсуждайте в переписке"
    days = None
    if need:
        days = next((d for d in cfg["form_days"] if d >= math.ceil(need / cfg["hours_per_day"])), cfg["form_days"][-1])
        if customer_days and days > customer_days:
            note += f"; это дольше срока заказчика ({customer_days} дн.)"
    return target, days, note


TASK_MIN = 500         # the Kwork bid form takes no task cheaper than this
SPLIT_FROM = 3000      # below this sum the bid is paid in one go: splitting a small order only adds steps


def _tasks(raw: list, total) -> list:
    """The work of the form price split into tasks for the bid form: [(name, price)], prices summing exactly to total.
    raw is the model's [(name, hours)]; hours only weigh the tasks. Empty when the order is paid in one go: a small
    sum, fewer than two tasks, or too little money for two tasks of the minimum price."""
    items = [(name, hours if hours > 0 else 1) for name, hours in raw if name]
    if not total or total < SPLIT_FROM:
        return []
    while len(items) > 2 and len(items) * TASK_MIN > total:  # too many for the money: fold the smallest into its neighbour
        i = min(range(len(items)), key=lambda k: items[k][1])
        j = i - 1 if i else 1
        items[j] = (items[j][0], items[j][1] + items[i][1])
        del items[i]
    if len(items) < 2:
        return []
    weight = sum(h for _, h in items)
    prices = [max(TASK_MIN, round(total * h / weight / 100) * 100) for _, h in items[:-1]]
    rest = total - sum(prices)
    while rest < TASK_MIN:  # the rounding up to the minimum ate the last task: take it back from the biggest
        k = prices.index(max(prices))
        if prices[k] - 100 < TASK_MIN:
            return []
        prices[k] -= 100
        rest += 100
    return [(name, price) for (name, _), price in zip(items, prices + [rest])]


def _ask_lines(asks: list[str]) -> list[str]:
    if not asks:
        return []
    return ["Заказчик прямо просит написать в отклике: " + "; ".join(ASKS[a] for a in asks) + ". Ответь на каждый пункт явно и один раз, "
            "обычными фразами, без ярлыков с двоеточием и без перечня в начале. Время в неделю, оплату за постоянную работу, образование "
            "и опыт ставь в начало отклика, сразу после приветствия; цену, срок и примеры работ дай там, где о них и так идёт речь, "
            "не повторяя. Отвечай только фактами из профиля и этой оценки. "
            "Если ответа в них нет, ничего не придумывай и не обходи вопрос: поставь на место ответа пометку в квадратных скобках, "
            "что туда вписать, например [часов в неделю] или [образование], исполнитель впишет сам."]


def _estimate(price, hidden: str, question: str, budget=None, stage=None, days=None, form_price=None, capped=False,
              asks=(), ongoing=False) -> str:
    """The figures for the bid writer, worked out here so the model never invents them."""
    money = lambda value: f"{value:,}".replace(",", " ")
    if ongoing:  # a hire for steady work, not a delivery: the project price, the basic package and the term mean nothing here
        lines = ["Формат: заказчик ищет человека на постоянную работу (полная или частичная занятость, оплата за время), а не разовый "
                 "проект. Вилку, базовый пакет, цену за проект и срок проекта не называй. Задачи для формы не нужны: верни пустой список tasks."]
        lines += _ask_lines(list(asks))
        if question:
            lines.append("Вопросы заказчику:" + "".join(f"{chr(10)}{i}. {q}" for i, q in enumerate(question.split(chr(10)), 1)))
        return chr(10).join(lines)
    term = (f"Срок {'базового пакета' if stage else 'работы'}: {days} дней, назови его." if days else
            "Срок: конкретных дат не называй, срок уточнится после ответа заказчика.")
    lines = [f"Вилка цены: от {money(price[0])} до {money(price[1])} рублей." if price else "Вилки цены нет: цену не называй.", term]
    if stage:
        lines.append(f"Бюджет заказчика {money(budget)} рублей, ниже вилки. Базовый пакет за его бюджет: {stage[0]}; цена базового пакета {money(stage[1])} рублей.")
    lines += _ask_lines(list(asks))
    if hidden:
        lines.append(f"Не входит в вилку, можно обсудить отдельно: {hidden}.")
    if question:
        lines.append("Вопросы заказчику:" + "".join(f"{chr(10)}{i}. {q}" for i, q in enumerate(question.split(chr(10)), 1)))
    else:
        lines.append("Вопросы заказчику: придумай сам, по существу задачи.")
    if form_price and not capped:
        what = "базовый пакет" if stage else "полный объём по нижней границе вилки"
        lines.append(f"В форму биржи ставится цена {money(form_price)} рублей: {what}. Задачи для формы (tasks) разбивают именно эту работу, "
                     "ровно то, что в отклике сказано про эту сумму, ничего сверх.")
    else:
        lines.append("Задачи для формы не нужны: верни пустой список tasks.")
    return chr(10).join(lines)


def _read_files(db, row, order: dict) -> None:
    """The customer's files, once per order: download, virus scan, text. The result goes into `order` for the model."""
    if not row["files"] or row["attach_note"] is not None:
        order["attach_note"], order["attach_text"] = row["attach_note"], row["attach_text"]
        return
    usage = []
    try:
        note, text = attachments.process(json.loads(row["files"]), usage)
    except attachments.LoginNeeded:
        alerts.problem(db, "freelance_login", "Kwork не пускает бота скачивать файлы заказов (cookie не работает или истекла). Заказы приходят без файлов, пока её не обновят.")
        note, text = "не скачаны (бот не вошёл в Kwork)", ""
    else:
        alerts.recovered(db, "freelance_login", "вход в Kwork для скачивания файлов снова работает.")
    finally:
        for spent in usage:
            store.log_usage(db, *spent)
    if attachments.MODEL_DOWN not in note:  # otherwise kept only once the order goes on (draft_order)
        orders.update(db, row["id"], attach_note=note, attach_text=text)
    order["attach_note"], order["attach_text"] = note, text


def draft_order(db, row, profile: str, cfg: dict) -> dict:
    """Screen one order and write its bid. Returns the fields to store: status `drafted` with the bid, or `skipped` with
    the reason. Raises RuntimeError when the model is down (nothing is stored then)."""
    order = dict(row)
    _read_files(db, row, order)
    verdict, usage = llm.screen_order(profile, order)
    store.log_usage(db, *usage)
    if attachments.MODEL_DOWN in str(order.get("attach_note") or ""):
        orders.update(db, row["id"], attach_note=order["attach_note"], attach_text=order["attach_text"])
    reason = " ".join(str(verdict.get("reason") or "").split())[:300]
    if verdict.get("fit") not in ("yes", "maybe"):
        return {"status": "skipped", "fit": "no", "reason": reason}
    about = " ".join(str(verdict.get("about") or "").split())
    if len(about) > 300:
        about = about[:300].rsplit(" ", 1)[0].rstrip(" .,;:") + "..."
    kind = verdict.get("kind") if verdict.get("kind") in KINDS else "other"
    low, high = _number(verdict.get("hours_min")), _number(verdict.get("hours_max"))
    ongoing = verdict.get("format") == "ongoing"  # a hire for steady work: no project price, no basic package
    price, price_note = (None, "") if ongoing else filters.quote(
        filters.price_range(kind, low, high, cfg), row["budget"], int(_number(verdict.get("market_rub"))), cfg)
    hidden, question, asks = _text_list(verdict.get("hidden")), _questions(verdict), _asks(verdict)
    stage = None if ongoing else _first_stage(kind, verdict, price, row["budget"], cfg)
    cap = row["price_cap"] if "price_cap" in row.keys() else None
    form_price, form_days, form_note = _form(price, stage, cap, high,
                                             _number(verdict.get("core_hours")) if verdict.get("core") else 0, row["days"], cfg)
    intended = stage[1] if stage else (price[0] if price else None)
    capped = bool(cap and intended and intended > cap)  # the form price is the exchange's ceiling, not a piece of work: no tasks for it
    research = _lookup(verdict, cfg)
    bid, form, usage = llm.write_bid(profile, order, _estimate(price, hidden, question, row["budget"], stage, form_days, form_price, capped,
                                                               asks, ongoing), research)
    store.log_usage(db, *usage)
    tasks = [] if capped else _tasks(form["tasks"], form_price)
    if not bid:  # an empty answer would be asked for again every pass until the order expires: end it here
        return {"status": "skipped", "fit": verdict["fit"], "reason": "модель не написала предложение"}
    flags = []
    if llm.suspicious(row["text"]) or llm.suspicious(order.get("attach_text") or ""):
        flags.append("в тексте заказа есть фраза, обращённая к ИИ; бот её не выполнял")
    check = " ".join(str(verdict.get("check") or "").split())[:200].rstrip(". ")
    if check:
        flags.append(f"заказчик просит в отклике: {check}. Это проверка внимательности, впиши сам, бот этого не делал")
    if ongoing:
        flags.append("заказчик ищет человека на постоянную работу, а не разовый проект: цену и срок в форму биржи ставьте сами")
    if guard.blanks(bid):
        flags.append("в предложении есть места в [квадратных скобках]: на эти вопросы заказчика бот не знает ответа, впишите сами")
    flags += [problem + ": уберите это перед отправкой" for problem in guard.bid_problems(bid, f"{row['title']} {row['text']} {order.get('attach_text') or ''}")]
    return {"status": "drafted", "fit": verdict["fit"], "kind": kind, "reason": reason, "about": about, "question": question, "hidden": hidden,
            "flag": ". ".join(flags), "hours_min": low, "hours_max": high, "price_min": price[0] if price else None,
            "price_max": price[1] if price else None, "price_note": price_note, "bid": bid,
            "form_price": form_price, "form_days": form_days, "form_note": form_note,
            "form_tasks": json.dumps(tasks, ensure_ascii=False) if tasks else "", "form_title": form["title"], "research": research}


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
    if not args.no_notify:
        try:
            snoozed.check(db)  # snoozed cards of switched-off sections: this cron line runs around the clock, so they are asked about here
        except Exception as e:  # noqa: BLE001 - a failed question must not stop the order pass
            print(f"snoozed check failed: {type(e).__name__}")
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
