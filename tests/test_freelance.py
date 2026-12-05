"""Freelance section: the Kwork page parser, the hand-made filter and the price formula. Needs no config.yaml and no network.
Run: python -m unittest discover -s tests -t .
"""
import json
import time
import unittest
from datetime import datetime, timezone

from jobbot.freelance import filters
from jobbot.freelance.adapters import AdapterError, Order, kwork

CFG = {
    "max_age_hours": 24, "min_budget_rub": 3000, "markup": 0.3,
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

    def test_old_order(self):
        self.assertEqual(filters.skip_reason(order(created=int(time.time()) - 30 * 3600), CFG), "старый заказ")

    def test_low_budget_but_no_budget_is_kept(self):
        self.assertIn("бюджет", filters.skip_reason(order(budget=1000), CFG))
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
