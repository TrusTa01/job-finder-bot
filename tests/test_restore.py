"""/restore (jobbot/listener.py): brings back the last cards dismissed with the button, from all three sections together.
No network: Telegram is mocked. Run: python -m unittest discover -s tests -t .
"""
import sqlite3
import time
import unittest
from unittest import mock

from jobbot import listener, store
from jobbot.freelance import orders as forders
from jobbot.freelance.adapters import Order
from jobbot.outreach import targets


class RestoreTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        for table in ("vacancies", "targets", "orders"):
            for column in (*(("dismissed_at INTEGER", "applied_at INTEGER") if table == "vacancies" else ("dead_at INTEGER",)), "message_id INTEGER"):
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
                except sqlite3.OperationalError:
                    pass
        now = int(time.time())
        self.db.execute("INSERT INTO vacancies (id, name, url, status, dismissed_at, first_seen) VALUES ('v1', 'V', 'u', 'dismissed', ?, ?)", (now - 300, now))
        self.target = self.db.execute("INSERT INTO targets (key, name, status, first_seen) VALUES ('t1', 'Студия', 'notified', ?)", (now,)).lastrowid
        self.order = forders.add(self.db, Order(key="kwork:1", exchange="kwork", title="Бот", text="x", url="u", created=now, expires=now + 86400))
        forders.update(self.db, self.order, status="notified")
        # a target removed by "Нет" on the snoozed question has no dead_at and must stay removed
        self.db.execute("INSERT INTO targets (key, name, status, first_seen) VALUES ('t2', 'Тихо', 'dead', ?)", (now,))
        self.db.commit()
        targets.mark_dead(self.db, self.target)
        forders.mark_dead(self.db, self.order)
        self.db.execute("UPDATE targets SET dead_at=? WHERE id=?", (now - 100, self.target))
        self.db.execute("UPDATE orders SET dead_at=? WHERE id=?", (now - 200, self.order))
        self.db.commit()
        self.replies = []
        for p in (mock.patch.object(listener.store, "connect", lambda: self.db), mock.patch.object(listener.notify, "send_card", return_value=77),
                  mock.patch.object(listener.notify, "format_vacancy", lambda row: "v"), mock.patch.object(listener.notify, "format_target", lambda row, **k: "t"),
                  mock.patch.object(listener.notify, "format_order", lambda row, **k: "o"), mock.patch.object(listener.time, "sleep"),
                  mock.patch.object(listener, "_reply", lambda message, text, **k: self.replies.append(text))):
            p.start()
            self.addCleanup(p.stop)

    def status(self, table, row_id):
        return self.db.execute(f"SELECT status FROM {table} WHERE id=?", (row_id,)).fetchone()[0]

    def test_newest_first_across_sections(self):
        listener._restore({}, ["2"])
        self.assertEqual(self.status("targets", self.target), "notified")
        self.assertEqual(self.status("orders", self.order), "notified")
        self.assertEqual(self.status("vacancies", "v1"), "dismissed")  # the oldest of the three stays

    def test_one_by_default_and_silent_dead_not_returned(self):
        listener._restore({}, [])
        self.assertEqual(self.status("targets", self.target), "notified")
        self.assertEqual(self.status("orders", self.order), "dead")
        listener._restore({}, ["20"])
        self.assertEqual(self.db.execute("SELECT status FROM targets WHERE key='t2'").fetchone()[0], "dead")

    def test_sent_order_comes_back_too(self):
        """Pressing "Откликнулся ✅" also removes the card: /restore returns it and the response mark is cleared."""
        now = int(time.time())
        sent = forders.add(self.db, Order(key="kwork:9", exchange="kwork", title="Откликнулся", text="x", url="u", created=now, expires=now + 86400))
        forders.update(self.db, sent, status="sent", sent_at=now - 10)
        listener._restore({}, [])
        self.assertEqual(self.status("orders", sent), "notified")
        self.assertIsNone(self.db.execute("SELECT sent_at FROM orders WHERE id=?", (sent,)).fetchone()[0])

    def test_nothing_to_restore(self):
        self.db.execute("UPDATE targets SET dead_at=NULL"); self.db.execute("UPDATE orders SET dead_at=NULL")
        self.db.execute("UPDATE vacancies SET status='notified'"); self.db.commit()
        listener._restore({}, [])
        self.assertIn("Нечего", self.replies[0])


if __name__ == "__main__":
    unittest.main()
