"""Redraw the cards that are already in the chat in the current layout, in place: the message text is replaced, no model calls, the
saved letters are used as they are, and the buttons are put back. A card that has no text messages under it yet (an old card with the
letter inside it) gets them as new messages at the end of the chat. Use it after the card layout changes.
Only cards the user has not answered yet are redrawn (vacancies without a mark, companies and orders still waiting)."""
import time

from . import cards, notify, settings


def _edit(chat: str, message_id: int, text: str, markup: dict) -> str:
    """'ok' when the card was redrawn, 'same' when it already looked like this, otherwise the reason it could not be edited."""
    reply = notify.call_api("editMessageText", {"chat_id": chat, "message_id": int(message_id), "text": text, "parse_mode": "HTML",
                                                "disable_web_page_preview": True, "reply_markup": markup})
    if reply.get("ok"):
        return "ok"
    reason = reply.get("description", "no answer")
    return "same" if "not modified" in reason else reason[:60]


def _texts_after(db, result: str, row, texts: list[str]) -> None:
    """After a successful redraw, send the card's texts once (a card that already has them is left alone)."""
    if result in ("ok", "same") and texts and not notify.has_texts(db, row["message_id"]):
        notify.send_texts(db, row["message_id"], texts)


def redraw_all(db) -> dict:
    """Counts by kind and result, for example {'vacancy ok': 26, 'order same': 1}."""
    chat = settings.get("TELEGRAM_CHAT_ID")
    counts: dict = {}

    def note(kind: str, result: str) -> None:
        counts[f"{kind} {result}"] = counts.get(f"{kind} {result}", 0) + 1

    for row in db.execute("SELECT * FROM vacancies WHERE status='notified' AND applied_at IS NULL AND message_id IS NOT NULL").fetchall():
        result = _edit(chat, row["message_id"], notify.format_vacancy(row), notify._keyboard(row["id"]))
        note("vacancy", result)
        _texts_after(db, result, row, notify.vacancy_texts(row))
        time.sleep(0.3)
    for row in db.execute("SELECT * FROM targets WHERE status='notified' AND message_id IS NOT NULL").fetchall():
        result = _edit(chat, row["message_id"], notify.format_target(row), notify.target_markup(row["id"]))
        note("target", result)
        _texts_after(db, result, row, cards.target_texts(row))
        time.sleep(0.3)
    for row in db.execute("SELECT * FROM orders WHERE status='notified' AND message_id IS NOT NULL").fetchall():
        result = _edit(chat, row["message_id"], notify.format_order(row), notify.order_markup(row["id"], row["url"]))
        note("order", result)
        _texts_after(db, result, row, notify.order_texts(row))
        time.sleep(0.3)
    return counts
