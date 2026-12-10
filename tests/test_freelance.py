"""Freelance section: the Kwork page parser, the hand-made filter and the price formula. Needs no config.yaml and no network.
Run: python -m unittest discover -s tests -t .
"""
import json
import time
import unittest
from unittest import mock
from datetime import datetime, timezone

import sqlite3

from jobbot import store
from jobbot.freelance import filters, orders as forders, run as frun
from jobbot.freelance.adapters import AdapterError, Order, kwork

CFG = {
    "min_budget_rub": 3000, "markup": 0.3,
    "stop_words": ["1с", "wordpress", "курсовая"],
    "rates_rub_per_hour": {"mobile": 1500, "web": 1000, "bot": 800},
}


def page(rows) -> str:
    state = {"wantsListData": {"pagination": {"data": rows}}}
    return "<html><script>window.stateData=" + json.dumps(state, ensure_ascii=False) + ";</script></html>"


def row(**over) -> dict:
    base = {"id": 101, "status": "active", "name": "Приложение на Flutter", "description": "Нужен &laquo;магазин&raquo;<br>на Android",
            "priceLimit": "15000.00", "max_days": 10, "category_id": "39", "date_create": "2026-12-04 22:27:47", "user": {"username": "someone"}}
    return {**base, **over}


def order(**over) -> Order:
    base = dict(key="kwork:1", exchange="kwork", title="Бот для магазина", text="Нужен бот в Telegram", url="u", created=int(time.time()) - 3600, budget=10000)
    return Order(**{**base, **over})


class ParseTests(unittest.TestCase):
    def test_reads_fields(self):
        (o,) = kwork.parse(page([row()]))
        self.assertEqual((o.key, o.title, o.budget, o.days, o.category, o.customer), ("kwork:101", "Приложение на Flutter", 15000, 10, "39", "someone"))
        self.assertEqual(o.url, "https://kwork.ru/projects/101/view")
        self.assertIn("«магазин»", o.text)  # entities decoded
        self.assertNotIn("<br>", o.text)

    def test_date_is_moscow_time(self):
        (o,) = kwork.parse(page([row(date_create="2026-12-04 22:27:47")]))
        self.assertEqual(o.created, int(datetime(2026, 12, 4, 19, 27, 47, tzinfo=timezone.utc).timestamp()))

    def test_reposted_order_is_dated_by_last_activation(self):
        (o,) = kwork.parse(page([row(date_create="2026-03-07 21:10:35", date_active="2026-12-09 22:12:31")]))
        self.assertEqual(o.created, int(datetime(2026, 12, 9, 19, 12, 31, tzinfo=timezone.utc).timestamp()))

    def test_skips_inactive_and_broken_rows(self):
        found = kwork.parse(page([row(id=1, status="archive"), "junk", {"name": "no id"}, row(id=2)]))
        self.assertEqual([o.key for o in found], ["kwork:2"])

    def test_missing_budget_is_none(self):
        (o,) = kwork.parse(page([row(priceLimit=None)]))
        self.assertIsNone(o.budget)

    def test_changed_layout_is_an_error_not_an_empty_list(self):
        with self.assertRaises(AdapterError):
            kwork.parse("<html>no data here</html>")
        with self.assertRaises(AdapterError):
            kwork.parse("<script>window.stateData={\"other\": 1};</script>")

    def test_no_orders_is_an_empty_list(self):
        self.assertEqual(kwork.parse(page([])), [])

    def test_page_count(self):
        state = {"wantsListData": {"pagination": {"data": [row()], "last_page": 3}}}
        orders, last = kwork.parse_page("<script>window.stateData=" + json.dumps(state) + ";</script>")
        self.assertEqual((len(orders), last), (1, 3))
        self.assertEqual(kwork.parse_page(page([row()]))[1], 1)  # no last_page: one page


class FetchTests(unittest.TestCase):
    """The Kwork list is not sorted by date, so every page must be read."""

    def setUp(self):
        self._get, self._sleep = kwork._get, kwork.time.sleep
        kwork.time.sleep = lambda s: None

    def tearDown(self):
        kwork._get, kwork.time.sleep = self._get, self._sleep

    def test_reads_every_page_and_sorts_newest_first(self):
        pages = {1: ([order(key="kwork:1", created=100)], 2), 2: ([order(key="kwork:2", created=900), order(key="kwork:1", created=100)], 2)}
        asked = []
        kwork._get = lambda category, page: (asked.append((category, page)) or pages[page])
        found = kwork.fetch({"kwork": {"categories": [41]}})
        self.assertEqual(asked, [(41, 1), (41, 2)])
        self.assertEqual([o.key for o in found], ["kwork:2", "kwork:1"])  # no repeats, newest first

    def test_one_category_failing_is_not_an_error_but_all_failing_is(self):
        def fake(category, page):
            if category == 39:
                raise AdapterError("HTTP 500")
            return [order(key="kwork:5")], 1
        kwork._get = fake
        self.assertEqual([o.key for o in kwork.fetch({"kwork": {"categories": [39, 41]}})], ["kwork:5"])
        with self.assertRaises(AdapterError):
            kwork.fetch({"kwork": {"categories": [39]}})

    def test_stops_at_max_pages(self):
        asked = []
        kwork._get = lambda category, page: (asked.append(page) or ([], 99))
        kwork.fetch({"kwork": {"categories": [41]}})
        self.assertEqual(len(asked), kwork.MAX_PAGES)


class FilterTests(unittest.TestCase):
    def test_good_order_passes(self):
        self.assertIsNone(filters.skip_reason(order(), CFG))

    def test_age_alone_never_skips(self):
        self.assertIsNone(filters.skip_reason(order(created=int(time.time()) - 400 * 24 * 3600), CFG))

    def test_low_budget_but_no_budget_is_kept(self):
        self.assertIn("бюджет", filters.skip_reason(order(budget=1000), CFG))

    def test_open_order_is_not_old_whatever_its_age(self):
        now = int(time.time())
        self.assertIsNone(filters.skip_reason(order(created=now - 90 * 24 * 3600, expires=now + 5 * 3600), CFG))

    def test_closed_order_is_skipped_even_when_fresh(self):
        now = int(time.time())
        self.assertEqual(filters.skip_reason(order(created=now - 3600, expires=now - 60), CFG), "сбор предложений закончился")

    def test_kwork_reads_when_bids_close(self):
        (o,) = kwork.parse(page([row(date_expire="2026-12-11 18:02:36")]))
        self.assertEqual(o.expires, int(datetime(2026, 12, 11, 15, 2, 36, tzinfo=timezone.utc).timestamp()))
        (o,) = kwork.parse(page([row()]))
        self.assertIsNone(o.expires)
        self.assertIsNone(filters.skip_reason(order(budget=None), CFG))

    def test_stop_words_are_whole_words(self):
        self.assertIn("стоп-слово", filters.skip_reason(order(text="Доработка WordPress сайта"), CFG))
        self.assertIn("стоп-слово", filters.skip_reason(order(title="Интеграция с 1С"), CFG))
        self.assertIsNone(filters.skip_reason(order(text="Скорость 1сек, wordpressive"), CFG))


class PriceTests(unittest.TestCase):
    def test_formula(self):
        # 20-30 h, +30%, 1500 rub/h: 39000 - 58500, rounded to 500
        self.assertEqual(filters.price_range("mobile", 20, 30, CFG), (39000, 58500))
        self.assertEqual(filters.price_range("bot", 10, 12, CFG), (10500, 12500))

    def test_no_figure_is_made_up(self):
        self.assertIsNone(filters.price_range("other", 10, 20, CFG))   # no rate for this kind
        self.assertIsNone(filters.price_range("mobile", 0, 0, CFG))    # the model could not estimate
        self.assertIsNone(filters.price_range("mobile", "x", 5, CFG))
        self.assertIsNone(filters.price_range("mobile", 10, 5, CFG))   # upside down


if __name__ == "__main__":
    unittest.main()


class FirstStageTests(unittest.TestCase):
    CFG = {"rates_rub_per_hour": {"bot": 800}, "markup": 0.3, "floor_share": 0.6}
    VERDICT = {"core": "bot with orders", "core_hours": 8}

    def test_offered_when_budget_is_below_range(self):
        from jobbot.freelance import run
        self.assertEqual(run._first_stage("bot", self.VERDICT, (19500, 26000), 5000, self.CFG), ("bot with orders", 5000))  # 8 500 by the formula, down to the budget (floor 5 000)

    def test_not_offered_without_reason(self):
        from jobbot.freelance import run
        for budget in (None, 0, 19500, 30000):
            self.assertIsNone(run._first_stage("bot", self.VERDICT, (19500, 26000), budget, self.CFG))
        self.assertIsNone(run._first_stage("bot", {"core": "", "core_hours": 8}, (19500, 26000), 5000, self.CFG))
        self.assertIsNone(run._first_stage("bot", {"core": "x", "core_hours": 40}, (19500, 26000), 5000, self.CFG))  # not cheaper even at the floor


class CollectTests(unittest.TestCase):
    """collect(): refresh known orders, revive reposted ones, expire the ones that left the exchange."""

    class Fake:
        NAME = LABEL = "kwork"
        MAX_ORDERS = 60

        def __init__(self, fresh):
            self.fresh = fresh

        def fetch(self, cfg):
            return self.fresh

    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(store.SCHEMA)
        self.now = int(time.time())

    def run_collect(self, fresh):
        fake = self.Fake(fresh)
        with mock.patch.object(frun, "adapters", lambda: {"kwork": fake}), mock.patch.object(frun.conf, "exchange_on", lambda db, name: True):
            return frun.collect(self.db, {**CFG, "min_budget_rub": 0, "stop_words": []})

    def status(self, key):
        return self.db.execute("SELECT status, expires FROM orders WHERE key=?", (key,)).fetchone()

    def test_reposted_order_comes_back(self):
        self.run_collect([order(key="kwork:1", category="41", expires=self.now - 60)])
        self.assertEqual(self.status("kwork:1")["status"], "filtered")
        self.run_collect([order(key="kwork:1", category="41", expires=self.now + 86400)])
        row = self.status("kwork:1")
        self.assertEqual(row["status"], "new")
        self.assertEqual(row["expires"], self.now + 86400)

    def test_order_that_left_the_list_expires(self):
        self.run_collect([order(key="kwork:1", category="41", expires=self.now + 3600), order(key="kwork:2", category="41", expires=self.now + 3600)])
        out = self.run_collect([order(key="kwork:2", category="41", expires=self.now + 3600)])
        self.assertEqual((self.status("kwork:1")["status"], self.status("kwork:2")["status"], out["gone"]), ("expired", "new", 1))

    def test_unread_category_does_not_expire_its_orders(self):
        self.run_collect([order(key="kwork:1", category="39", expires=self.now + 3600), order(key="kwork:2", category="41", expires=self.now + 3600)])
        self.run_collect([order(key="kwork:2", category="41", expires=self.now + 3600)])
        self.assertEqual(self.status("kwork:1")["status"], "new")

    def test_known_order_without_expiry_gets_it(self):
        self.run_collect([order(key="kwork:1", category="41")])
        self.run_collect([order(key="kwork:1", category="41", expires=self.now + 3600)])
        self.assertEqual(self.status("kwork:1")["expires"], self.now + 3600)


class QuestionsTests(unittest.TestCase):
    def test_list_and_old_single_question(self):
        from jobbot.freelance import run
        self.assertEqual(run._questions({"questions": [" Какая  CRM? ", "", 5, "Есть ли API?"]}), "Какая CRM?\nЕсть ли API?")
        self.assertEqual(run._questions({"question": "Какая CRM?"}), "Какая CRM?")
        self.assertEqual(run._questions({"questions": [f"q{i}" for i in range(9)]}).count("\n"), 4)
        self.assertEqual(run._questions({}), "")


class QuoteTests(unittest.TestCase):
    CFG = {"floor_share": 0.6}

    def test_formula_when_nothing_is_lower(self):
        self.assertEqual(filters.quote((12000, 18000), None, 0, self.CFG), ((12000, 18000), ""))
        self.assertEqual(filters.quote((12000, 18000), 15000, 20000, self.CFG), ((12000, 18000), ""))
        self.assertEqual(filters.quote(None, 5000, 0, self.CFG), (None, ""))

    def test_low_budget_comes_down_to_the_floor(self):
        (low, high), note = filters.quote((12000, 18000), 5000, 0, self.CFG)
        self.assertEqual((low, high), (7000, 9000))
        self.assertIn("пол 60%", note)

    def test_market_lifts_a_placeholder_budget_and_caps_the_top(self):
        self.assertEqual(filters.quote((12000, 18000), 500, 8000, self.CFG)[0], (8000, 10500))
        self.assertEqual(filters.quote((1200000, 1500000), None, 800000, self.CFG)[0], (800000, 1040000))
