"""Redraw the cards that are already in the chat in the current layout, in place: the message text is replaced (no new messages,
no model calls, the saved letters are used as they are) and the buttons are put back. Use it after the card layout changes.
Only cards the user has not answered yet are redrawn (vacancies without a mark, companies and orders still waiting)."""
import time

from . import notify, settings


def _edit(chat: str, message_id: int, text: str, markup: dict) -> str:
    """'ok' when the card was redrawn, 'same' when it already looked like this, otherwise the reason it could not be edited."""
    payload = {"chat_id": chat, "message_id": int(message_id), "text": text, "parse_mode": "HTML",
               "disable_web_page_preview": True, "reply_markup": markup}
    reply = notify.call_api("editMessageText", payload)
    for _ in range(3):  # Telegram limits edits per chat: wait as long as it says and try again
        wait = (reply.get("parameters") or {}).get("retry_after")
        if reply.get("ok") or not wait:
            break
        time.sleep(int(wait) + 1)
        reply = notify.call_api("editMessageText", payload)
    if reply.get("ok"):
        return "ok"
    reason = reply.get("description", "no answer")
    return "same" if "not modified" in reason else reason[:60]


def redraw_all(db) -> dict:
    """Counts by kind and result, for example {'vacancy ok': 26, 'order same': 1}."""
    chat = settings.get("TELEGRAM_CHAT_ID")
    counts: dict = {}

    def note(kind: str, result: str) -> None:
        counts[f"{kind} {result}"] = counts.get(f"{kind} {result}", 0) + 1

    for row in db.execute("SELECT * FROM vacancies WHERE status='notified' AND applied_at IS NULL AND message_id IS NOT NULL").fetchall():
        note("vacancy", _edit(chat, row["message_id"], notify.format_vacancy(row), notify._keyboard(row["id"])))
        time.sleep(0.3)
    for row in db.execute("SELECT * FROM targets WHERE status='notified' AND message_id IS NOT NULL").fetchall():
        note("target", _edit(chat, row["message_id"], notify.format_target(row), notify.target_markup(row["id"])))
        time.sleep(0.3)
    for row in db.execute("SELECT * FROM orders WHERE status='notified' AND message_id IS NOT NULL").fetchall():
        note("order", _edit(chat, row["message_id"], notify.format_order(row), notify.order_markup(row["id"], row["url"])))
        time.sleep(0.3)
    return counts
