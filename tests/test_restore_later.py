"""/restore_later (jobbot/snoozed.restore_all): every snoozed card comes back at once, whether its time is up or not.
No network: Telegram is mocked. Run: python -m unittest discover -s tests -t .
"""
import sqlite3
import time
import unittest
from unittest import mock

from jobbot import listener, snoozed, store
from jobbot.freelance import orders as forders
from jobbot.freelance.adapters import Order


class RestoreLaterTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        for column in ("message_id INTEGER", "later_at INTEGER"):
            try:
                self.db.execute(f"ALTER TABLE vacancies ADD COLUMN {column}")
            except sqlite3.OperationalError:
                pass
        now = int(time.time())
        self.db.execute("INSERT INTO vacancies (id, name, url, status, later_at, notified_at, first_seen) VALUES ('v1', 'V', 'u', 'later', ?, 5, ?)",
                        (now + 86400, now))  # not due yet
        self.db.execute("INSERT INTO targets (key, name, status, follow_up_at, first_seen) VALUES ('t1', 'Студия', 'later', ?, ?)", (now + 86400, now))
        self.order = forders.add(self.db, Order(key="kwork:1", exchange="kwork", title="Бот", text="x", url="u", created=now, expires=now + 86400))
        forders.update(self.db, self.order, status="later", later_at=now + 3600, notified_at=5)
        self.closed = forders.add(self.db, Order(key="kwork:2", exchange="kwork", title="Закрыт", text="x", url="u", created=now, expires=now - 10))
        forders.update(self.db, self.closed, status="later", later_at=now + 3600)
        self.db.commit()
        self.send = mock.Mock(return_value=77)
        for p in (mock.patch.object(snoozed.notify, "send_card", self.send), mock.patch.object(snoozed, "SEND_PAUSE", 0),
                  mock.patch.object(snoozed.notify, "format_vacancy", lambda row: "v"),
                  mock.patch.object(snoozed.notify, "format_target", lambda row, **k: "t"), mock.patch.object(snoozed.notify, "target_markup", lambda *a: {}),
                  mock.patch.object(snoozed.notify, "format_order", lambda row, **k: "o"), mock.patch.object(snoozed.notify, "order_markup", lambda *a: {})):
            p.start()
            self.addCleanup(p.stop)

    def one(self, sql):
        return tuple(self.db.execute(sql).fetchone())

    def test_all_come_back_before_their_time_and_free_no_cap_slot(self):
        self.assertEqual(snoozed.restore_all(self.db), (3, 3))
        self.assertEqual(self.one("SELECT status, message_id, notified_at FROM vacancies"), ("notified", 77, 5))
        self.assertEqual(self.one("SELECT status, message_id FROM targets"), ("notified", 77))
        self.assertEqual(self.one(f"SELECT status, message_id, notified_at FROM orders WHERE id={self.order}"), ("notified", 77, 5))
        self.assertEqual(self.one(f"SELECT status FROM orders WHERE id={self.closed}"), ("expired",))

    def test_failed_send_stays_snoozed(self):
        self.send.side_effect = [77, None]
        self.assertEqual(snoozed.restore_all(self.db), (1, 3))
        self.assertEqual(self.one("SELECT status FROM vacancies"), ("notified",))
        self.assertEqual(self.one("SELECT status FROM targets"), ("later",))
        self.assertEqual(self.one(f"SELECT status FROM orders WHERE id={self.order}"), ("later",))

    def test_nothing_snoozed(self):
        for table in ("vacancies", "targets", "orders"):
            self.db.execute(f"UPDATE {table} SET status='notified'")
        self.assertEqual(snoozed.restore_all(self.db), (0, 0))


class CommandTests(unittest.TestCase):
    def test_chat_command_reaches_the_restore(self):
        replies = []
        inline = lambda target, daemon: mock.Mock(start=target)
        with mock.patch.object(listener.snoozed, "restore_all", return_value=(0, 0)), mock.patch.object(listener.store, "connect"), \
                mock.patch.object(listener.threading, "Thread", inline), mock.patch.object(listener, "_delete_message"), \
                mock.patch.object(listener, "_reply", lambda message, text, **k: replies.append(text)):
            for _ in range(2):  # the second press works too: the guard is released
                listener._handle_message({"chat": {"id": 1}, "text": "/restore_later"}, "1")
        self.assertEqual(replies, ["Отложенных карточек нет."] * 2)


if __name__ == "__main__":
    unittest.main()
