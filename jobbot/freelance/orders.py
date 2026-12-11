"""The `orders` table: everything the freelance section saw and what became of it."""
import json
import time

from .adapters import Order

FIELDS = ("key", "exchange", "title", "text", "url", "customer", "category", "budget", "days", "created", "expires", "price_cap", "offers")


def known_keys(db) -> set[str]:
    return {r["key"] for r in db.execute("SELECT key FROM orders")}


def add(db, order: Order, status: str = "new", reason: str = "") -> int:
    row = {f: getattr(order, f) for f in FIELDS}
    row["files"] = json.dumps(order.files, ensure_ascii=False) if order.files else ""
    row.update(status=status, reason=reason, first_seen=int(time.time()))
    if status == "filtered":
        row["text"] = ""  # a skipped order only needs to be remembered, not kept
    cur = db.execute(f"INSERT OR IGNORE INTO orders ({', '.join(row)}) VALUES ({', '.join(':' + k for k in row)})", row)
    db.commit()
    return cur.lastrowid


def get(db, order_id: int):
    return db.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()


def update(db, order_id: int, **fields) -> None:
    db.execute(f"UPDATE orders SET {', '.join(k + '=?' for k in fields)} WHERE id=?", (*fields.values(), order_id))
    db.commit()


def mark_dead(db, order_id: int) -> None:
    """The user pressed "Неинтересно": final, but the time is kept so /restore can bring the card back."""
    update(db, order_id, status="dead", dead_at=int(time.time()))


def removed(db, limit: int):
    """Orders whose card the user removed with a button ("Откликнулся ✅" or "Неинтересно ❌"), newest first, with the time in gone_at (/restore)."""
    return db.execute(
        "SELECT *, CASE WHEN status='dead' THEN dead_at ELSE sent_at END AS gone_at FROM orders "
        "WHERE (status='dead' AND dead_at IS NOT NULL) OR (status='sent' AND sent_at IS NOT NULL) ORDER BY gone_at DESC LIMIT ?", (limit,)).fetchall()


def mark_restored(db, order_id: int, message_id: int) -> None:
    """/restore sent the card again (notified_at stays, so it is not counted as a new card today)."""
    update(db, order_id, status="notified", message_id=message_id, dead_at=None, sent_at=None)


def waiting(db, status: str):
    return db.execute("SELECT * FROM orders WHERE status=? ORDER BY created DESC", (status,)).fetchall()


def cards_last_day(db) -> int:
    return db.execute("SELECT COUNT(*) FROM orders WHERE notified_at>=?", (int(time.time()) - 86400,)).fetchone()[0]


def due_later(db):
    return db.execute("SELECT * FROM orders WHERE status='later' AND later_at<=? ORDER BY later_at", (int(time.time()),)).fetchall()


def mark_notified(db, order_id: int, message_id: int) -> None:
    update(db, order_id, status="notified", notified_at=int(time.time()), message_id=message_id)


def mark_sent(db, order_id: int) -> None:
    update(db, order_id, status="sent", sent_at=int(time.time()))


def mark_later(db, order_id: int, hours: int) -> None:
    update(db, order_id, status="later", later_at=int(time.time()) + hours * 3600)


def funnel(db) -> dict[str, int]:
    return {r["status"]: r["n"] for r in db.execute("SELECT status, COUNT(*) AS n FROM orders GROUP BY status")}
