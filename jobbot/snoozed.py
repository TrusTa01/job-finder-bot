"""Snoozed cards of a switched-off section. A section that is off (/hidden off, /freelance_off) runs no pass, so its
"Позже" cards would never come back. Once their time is up, orders whose bids have closed are dropped, and one
question goes to the chat: return the rest? "Да" sends the cards (even with the section off), "Нет" removes them.
check() runs from the freelance cron line (every 5 minutes, around the clock); the listener calls answer() on a button.
"""
import json
import time

from . import notify, store
from .freelance import conf as freelance_conf, orders
from .outreach import conf as outreach_conf, targets

META = "snoozed_question"   # the open question: {"msg": message id, "targets": [ids], "orders": [ids]}
SEND_PAUSE = 1.2           # seconds between returned cards: a burst of fifty would hit Telegram's rate limit


def _asked(db) -> dict:
    try:
        value = json.loads(store.get_meta(db, META, "") or "{}")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def due(db) -> dict:
    """Snoozed cards whose time is up, of the sections that are off: {"targets": [ids], "orders": [ids]}.
    An order whose bids have closed is not worth a question: it expires here."""
    found = {"targets": [], "orders": []}
    if not outreach_conf.enabled(db):
        found["targets"] = [row["id"] for row in targets.due_later(db)]
    if not freelance_conf.enabled(db):
        now = int(time.time())
        for row in orders.due_later(db):
            if row["expires"] and row["expires"] < now:
                orders.update(db, row["id"], status="expired")
            else:
                found["orders"].append(row["id"])
    return found


def _question(found: dict) -> str:
    parts = [f"скрытый рынок {len(found['targets'])}" if found["targets"] else "", f"заказы {len(found['orders'])}" if found["orders"] else ""]
    return ("⏰ Вышел срок «Позже» у отложенных карточек: " + ", ".join(p for p in parts if p) + ". "
            "Их раздел сейчас выключен, поэтому сам бот их не пришлёт. Вернуть?\n"
            "Да: пришлю карточки. Нет: уберу их.")


def check(db) -> None:
    """Ask once about the snoozed cards that are due. The same question is not sent twice; when the set changes, the old
    question is replaced by a new one. Nothing is asked while the bot is paused (/stop). Two cron lines call it (the
    vacancy pass and the freelance pass) and can meet at :00; the second one waits for nothing and skips."""
    if store.get_meta(db, "paused", "0") == "1":
        return
    lock = _lock()
    if lock is None:
        return
    with lock:
        _check(db)


def _lock():
    """An exclusive lock on data/snoozed.lock, or None when another pass holds it. Windows has no fcntl: no lock there."""
    from .settings import DATA_DIR
    handle = open(DATA_DIR / "snoozed.lock", "w")
    try:
        import fcntl
    except ImportError:
        return handle
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def _check(db) -> None:
    found = due(db)
    asked = _asked(db)
    if found == {key: asked.get(key, []) for key in found}:
        return
    if asked.get("msg"):
        notify.call_api("deleteMessage", {"chat_id": _chat(), "message_id": int(asked["msg"])})
    if not found["targets"] and not found["orders"]:
        store.set_meta(db, META, "")
        return
    markup = {"inline_keyboard": [[{"text": "Да, вернуть", "callback_data": "snz:yes"}, {"text": "Нет, убрать", "callback_data": "snz:no"}]]}
    message_id = notify.send_card(_question(found), markup=markup)
    store.set_meta(db, META, json.dumps({**found, "msg": message_id}) if message_id else "")


def _chat():
    from . import settings
    return settings.get("TELEGRAM_CHAT_ID")


def answer(db, yes: bool) -> str:
    """The user pressed Да or Нет. Only cards that are still snoozed are touched (a card answered in the meantime stays
    as it is). A card Telegram did not take stays snoozed, so the next check asks about it again. Returns the result line."""
    asked = _asked(db)
    store.set_meta(db, META, "")
    done = 0
    for target_id in asked.get("targets", []):
        row = targets.get(db, target_id)
        if not row or row["status"] != "later":
            continue
        if yes:
            message_id = notify.send_card(notify.format_target(row, returned=True), markup=notify.target_markup(target_id), parse_mode="HTML")
            if message_id is None:
                continue
            targets.mark_returned(db, target_id, message_id)
            time.sleep(SEND_PAUSE)
        else:
            targets.set_status(db, target_id, "dead")
        done += 1
    for order_id in asked.get("orders", []):
        row = orders.get(db, order_id)
        if not row or row["status"] != "later":
            continue
        if yes:
            message_id = notify.send_card(notify.format_order(row, returned=True), markup=notify.order_markup(order_id, row["url"]), parse_mode="HTML")
            if message_id is None:
                continue
            orders.mark_notified(db, order_id, message_id)
            time.sleep(SEND_PAUSE)
        else:
            orders.update(db, order_id, status="dead")
        done += 1
    return f"Вернул отложенных карточек: {done}." if yes else f"Убрал отложенных карточек: {done}."


def restore_all(db) -> tuple[int, int]:
    """/restore_later: every snoozed card of all sections comes back now, its time up or not, a section switched off or not.
    notified_at stays as it was, so the returned cards take no place in the daily limits. Orders whose bids have closed
    expire instead. Stops at the first card Telegram does not take; the rest stay snoozed. Returns (returned, total)."""
    now = int(time.time())
    cards = [("v", row["id"]) for row in db.execute("SELECT id FROM vacancies WHERE status='later' ORDER BY later_at")]
    cards += [("t", row["id"]) for row in db.execute("SELECT id FROM targets WHERE status='later' ORDER BY follow_up_at")]
    for row in db.execute("SELECT id, expires FROM orders WHERE status='later' ORDER BY later_at").fetchall():
        if row["expires"] and row["expires"] < now:
            orders.update(db, row["id"], status="expired")
        else:
            cards.append(("o", row["id"]))
    done = 0
    for kind, card_id in cards:
        table = {"v": "vacancies", "t": "targets", "o": "orders"}[kind]
        row = db.execute(f"SELECT * FROM {table} WHERE id=?", (card_id,)).fetchone()
        if row["status"] != "later":
            continue  # a regular pass returned it while the earlier ones were being sent
        if kind == "v":
            message_id = notify.send_card(notify.format_vacancy(row), card_id, parse_mode="HTML")
        elif kind == "t":
            message_id = notify.send_card(notify.format_target(row, returned=True), markup=notify.target_markup(card_id), parse_mode="HTML")
        else:
            message_id = notify.send_card(notify.format_order(row, returned=True), markup=notify.order_markup(card_id, row["url"]), parse_mode="HTML")
        if message_id is None:
            break
        if kind == "v":
            db.execute("UPDATE vacancies SET status='notified', message_id=? WHERE id=?", (message_id, card_id))
            db.commit()
        elif kind == "t":
            targets.mark_returned(db, card_id, message_id)
        else:
            orders.update(db, card_id, status="notified", message_id=message_id)
        done += 1
        time.sleep(SEND_PAUSE)
    return done, len(cards)
