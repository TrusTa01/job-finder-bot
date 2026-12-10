"""/rebuild and freelance orders: which orders are rebuilt and what happens to their cards. No network, no model.
Run: python -m unittest discover -s tests -t .
"""
import sqlite3
import time
import unittest
from unittest import mock

from jobbot import store
from jobbot.freelance import orders as forders, run as frun
from jobbot.freelance.adapters import Order
from tools import rebuild_drafts as rb

DRAFT = {"status": "drafted", "fit": "yes", "kind": "bot", "reason": "моё", "question": "", "hidden": "", "flag": "",
         "hours_min": 5, "hours_max": 8, "price_min": 8000, "price_max": 10000, "price_note": "", "bid": "новый отклик"}


class RebuildOrdersTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        if "price_note" not in {c[1] for c in self.db.execute("PRAGMA table_info(orders)")}:
            self.db.execute("ALTER TABLE orders ADD COLUMN price_note TEXT")  # store.connect() adds it on the server
        now = int(time.time())
        self.ids = {}
        for status in ("notified", "later", "sent", "dead", "skipped", "expired", "filtered", "drafted"):
            oid = forders.add(self.db, Order(key=f"kwork:{status}", exchange="kwork", title="t", text="x", url="u", created=now, budget=10000, expires=now + 86400))
            forders.update(self.db, oid, status=status, bid="старый", message_id=50, notified_at=now - 60)
            self.ids[status] = oid
        closed = forders.add(self.db, Order(key="kwork:closed", exchange="kwork", title="t", text="x", url="u", created=now, budget=1, expires=now - 60))
        forders.update(self.db, closed, status="notified")
        patches = [mock.patch.object(frun.conf, "enabled", lambda db: True), mock.patch.object(frun.conf, "load_profile", lambda: "профиль"),
                   mock.patch.object(frun.conf, "cfg", lambda: {}), mock.patch.object(rb, "_cancelled", lambda: False),
                   mock.patch.object(rb.limits, "budget_usd", lambda db: 100.0), mock.patch.object(rb, "_retire_old_card"),
                   mock.patch.object(rb.notify, "send_card", return_value=77), mock.patch.object(rb.notify, "format_order", lambda row: "card"),
                   mock.patch.object(rb.notify, "order_markup", lambda *a: {})]
        self.mocks = [p.start() for p in patches]
        for p in patches:
            self.addCleanup(p.stop)

    def status(self, key):
        return forders.get(self.db, self.ids[key])

    def test_only_shown_and_snoozed_open_orders(self):
        rows = rb._open_orders(self.db)
        self.assertEqual({r["id"] for r in rows}, {self.ids["notified"], self.ids["later"]})

    def test_section_off_or_no_profile_gives_none(self):
        with mock.patch.object(frun.conf, "load_profile", lambda: None):
            self.assertIsNone(rb._open_orders(self.db))
        with mock.patch.object(frun.conf, "enabled", lambda db: False):
            self.assertIsNone(rb._open_orders(self.db))

    def test_shown_card_is_replaced_snoozed_keeps_its_time(self):
        with mock.patch.object(frun, "draft_order", lambda *a: dict(DRAFT)):
            done, failed, removed = rb._rebuild_orders(self.db, rb._open_orders(self.db))
        self.assertEqual((done, failed, removed), (2, 0, 0))
        shown, snoozed = self.status("notified"), self.status("later")
        self.assertEqual((shown["status"], shown["message_id"], shown["bid"]), ("notified", 77, "новый отклик"))
        self.assertEqual((snoozed["status"], snoozed["bid"]), ("later", "новый отклик"))
        self.assertEqual(rb.notify.send_card.call_count, 1)
        self.assertEqual(self.status("sent")["bid"], "старый")

    def test_rebuilt_card_does_not_take_a_slot_of_the_daily_limit(self):
        forders.update(self.db, self.ids["notified"], notified_at=int(time.time()) - 2 * 86400)
        before = forders.cards_last_day(self.db)
        with mock.patch.object(frun, "draft_order", lambda *a: dict(DRAFT)):
            rb._rebuild_orders(self.db, rb._open_orders(self.db))
        self.assertEqual(forders.cards_last_day(self.db), before)

    def test_order_answered_during_the_rebuild_is_left_alone(self):
        rows = rb._open_orders(self.db)
        forders.mark_sent(self.db, self.ids["notified"])  # the user pressed "sent" while vacancies were rebuilt
        with mock.patch.object(frun, "draft_order", lambda *a: dict(DRAFT)):
            done, _, _ = rb._rebuild_orders(self.db, rows)
        self.assertEqual(done, 1)
        self.assertEqual((self.status("notified")["status"], self.status("notified")["bid"]), ("sent", "старый"))
        rb.notify.send_card.assert_not_called()

    def test_empty_bid_keeps_the_old_card(self):
        with mock.patch.object(frun, "draft_order", lambda *a: {"status": "skipped", "fit": "yes", "reason": "модель не написала предложение"}):
            self.assertEqual(rb._rebuild_orders(self.db, rb._open_orders(self.db)), (0, 2, 0))
        self.assertEqual((self.status("notified")["status"], self.status("notified")["bid"]), ("notified", "старый"))
        rb._retire_old_card.assert_not_called()

    def test_rejected_order_loses_card_and_is_skipped(self):
        with mock.patch.object(frun, "draft_order", lambda *a: {"status": "skipped", "fit": "no", "reason": "не моё"}):
            done, failed, removed = rb._rebuild_orders(self.db, rb._open_orders(self.db))
        self.assertEqual((done, removed), (0, 2))
        self.assertEqual(self.status("notified")["status"], "skipped")
        rb._retire_old_card.assert_called_once()

    def test_model_down_leaves_order_as_it_was(self):
        def down(*a):
            raise RuntimeError
        with mock.patch.object(frun, "draft_order", down):
            self.assertEqual(rb._rebuild_orders(self.db, rb._open_orders(self.db)), (0, 2, 0))
        self.assertEqual(self.status("notified")["bid"], "старый")


class RetireCardTests(unittest.TestCase):
    """The old card goes away even when its first show was long ago: a returned card is a fresh message."""

    def test_deletion_is_tried_whatever_the_first_show_time(self):
        row = {"message_id": 5, "notified_at": int(time.time()) - 5 * 86400}
        with mock.patch.object(rb.notify, "call_api", return_value={"ok": True}) as api, mock.patch.object(rb.settings, "get", return_value="1"):
            rb._retire_old_card(row)
        self.assertEqual([c.args[0] for c in api.call_args_list], ["deleteMessage"])

    def test_text_is_replaced_when_telegram_refuses(self):
        with mock.patch.object(rb.notify, "call_api", return_value={"ok": False}) as api, mock.patch.object(rb.settings, "get", return_value="1"):
            rb._retire_old_card({"message_id": 5, "notified_at": 0})
        self.assertEqual([c.args[0] for c in api.call_args_list], ["deleteMessage", "editMessageText"])


class PickTests(unittest.TestCase):
    """--last N takes the N newest over all sections together; --days cuts by age first."""

    def test_last_takes_the_latest_cards_of_all_sections(self):
        now = time.time()
        r = lambda i, d, m=None: {"id": i, "first_seen": now - d * 86400, "message_id": m}
        ids = lambda got: {k: [x["id"] for x in v] for k, v in got.items()}
        got = rb._pick({"vacancies": [r("v5", 5, 10), r("v0", 0, 40)], "targets": [r("t1", 1, 30), r("t4", 4, 50)], "orders": [r("o2", 2, 20)]}, 3, None)
        self.assertEqual(ids(got), {"vacancies": ["v0"], "targets": ["t4", "t1"], "orders": []})  # t4 was found earlier but its card came last
        got = rb._pick({"vacancies": [], "targets": [r("queued", 0), r("shown", 3, 7)], "orders": []}, 1, None)
        self.assertEqual(ids(got)["targets"], ["shown"])  # a queued target has no card in the chat: never the "latest"
        got = rb._pick({"vacancies": [r("v5", 5), r("v0", 0)], "targets": [r("t1", 1)], "orders": []}, None, 3)
        self.assertEqual(ids(got), {"vacancies": ["v0"], "targets": ["t1"], "orders": []})


if __name__ == "__main__":
    unittest.main()
