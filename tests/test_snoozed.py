"""Snoozed cards of switched-off sections (jobbot/snoozed.py): one question, no repeats, Да returns, Нет removes.
No network: Telegram calls are mocked. Run: python -m unittest discover -s tests -t .
"""
import sqlite3
import time
import unittest
from unittest import mock

from jobbot import snoozed, store
from jobbot.freelance import orders as forders
from jobbot.freelance.adapters import Order


class SnoozedTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        now = int(time.time())
        self.target = self.db.execute("INSERT INTO targets (key, name, status, follow_up_at, first_seen) VALUES ('t1', 'Студия', 'later', ?, ?)",
                                      (now - 60, now)).lastrowid
        self.db.execute("INSERT INTO targets (key, name, status, follow_up_at, first_seen) VALUES ('t2', 'Не пора', 'later', ?, ?)", (now + 3600, now))
        self.order = forders.add(self.db, Order(key="kwork:1", exchange="kwork", title="Бот", text="x", url="u", created=now, expires=now + 86400))
        forders.update(self.db, self.order, status="later", later_at=now - 60)
        self.closed = forders.add(self.db, Order(key="kwork:2", exchange="kwork", title="Старый", text="x", url="u", created=now, expires=now - 60))
        forders.update(self.db, self.closed, status="later", later_at=now - 60)
        self.db.commit()
        self.off = {"hidden": False, "freelance": False}
        patches = [mock.patch.object(snoozed.outreach_conf, "enabled", lambda db: self.off["hidden"]),
                   mock.patch.object(snoozed.freelance_conf, "enabled", lambda db: self.off["freelance"]),
                   mock.patch.object(snoozed.notify, "send_card", return_value=90), mock.patch.object(snoozed.notify, "call_api", return_value={}),
                   mock.patch.object(snoozed.notify, "format_target", lambda row, **k: "card"), mock.patch.object(snoozed.notify, "target_markup", lambda *a: {}),
                   mock.patch.object(snoozed.notify, "format_order", lambda row, **k: "card"), mock.patch.object(snoozed.notify, "order_markup", lambda *a: {}),
                   mock.patch.object(snoozed, "_chat", lambda: "1"), mock.patch.object(snoozed, "SEND_PAUSE", 0)]
        self.mocks = {p.attribute: p.start() for p in patches}
        for p in patches:
            self.addCleanup(p.stop)

    def status(self, table, row_id):
        return self.db.execute(f"SELECT status FROM {table} WHERE id=?", (row_id,)).fetchone()[0]

    def test_asks_once_about_due_cards_of_switched_off_sections(self):
        snoozed.check(self.db)
        send = self.mocks["send_card"]
        self.assertEqual(send.call_count, 1)
        self.assertIn("скрытый рынок 1, заказы 1", send.call_args[0][0])  # the closed order is not asked about
        self.assertEqual(self.status("orders", self.closed), "expired")
        snoozed.check(self.db)
        self.assertEqual(send.call_count, 1)  # the same question is not sent twice

    def test_section_that_is_on_returns_its_own_cards(self):
        self.off.update(hidden=True, freelance=True)
        snoozed.check(self.db)
        self.mocks["send_card"].assert_not_called()

    def test_nothing_asked_while_paused(self):
        store.set_meta(self.db, "paused", "1")
        snoozed.check(self.db)
        self.mocks["send_card"].assert_not_called()

    def test_yes_returns_the_cards(self):
        snoozed.check(self.db)
        self.assertIn("2", snoozed.answer(self.db, True))
        self.assertEqual((self.status("targets", self.target), self.status("orders", self.order)), ("notified", "notified"))
        snoozed.check(self.db)
        self.assertEqual(self.mocks["send_card"].call_count, 3)  # the question and two cards; nothing new to ask

    def test_no_removes_them(self):
        snoozed.check(self.db)
        snoozed.answer(self.db, False)
        self.assertEqual((self.status("targets", self.target), self.status("orders", self.order)), ("dead", "dead"))

    def test_changed_set_replaces_the_question(self):
        snoozed.check(self.db)
        self.db.execute("UPDATE targets SET follow_up_at=? WHERE key='t2'", (int(time.time()) - 1,))
        self.db.commit()
        snoozed.check(self.db)
        self.assertEqual(self.mocks["send_card"].call_count, 2)
        self.mocks["call_api"].assert_called_once()  # the old question was deleted
        self.assertIn("скрытый рынок 2", self.mocks["send_card"].call_args[0][0])


if __name__ == "__main__":
    unittest.main()
