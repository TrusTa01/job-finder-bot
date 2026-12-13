"""The Telegram card of an order: layout, HTML escaping of outside text, empty fields."""
import unittest

from jobbot.freelance import card


def row(**over):
    base = dict(exchange="kwork", title="Бот для магазина", kind="bot", fit="yes", reason="Понятная задача по боту.", budget=8000, days=5,
                customer="ivan", flag="", attach_note="", price_min=14500, price_max=21000, hours_min=14, hours_max=20,
                hidden="Админка; Хостинг и домен", question="Какая соцсеть?", bid="Здравствуйте! Сделаю бота.", url="https://kwork.ru/projects/1/view")
    return {**base, **over}


class CardTests(unittest.TestCase):
    def test_layout(self):
        text = card.format_order(row())
        for part in ("🛒 <b>Kwork</b> · бот или Mini App", "<b>Бот для магазина</b>", "💵 бюджет заказчика 8 000 ₽", "⏱ срок 5 дн.", "🟢 Подходит",
                     "💰 <b>Вилка:</b> 14 500 - 21 000 ₽", "• Админка", "• Хостинг и домен", "<pre>Здравствуйте! Сделаю бота.</pre>"):
            self.assertIn(part, text)
        self.assertNotIn("Вопрос", text)  # questions to the customer live in the bid itself, not on the card

    def test_about_goes_right_under_the_title(self):
        text = card.format_order(row(about="Нужен бот, который продаёт <подписку>."))
        self.assertIn("<b>Бот для магазина</b>\n<i>Нужен бот, который продаёт &lt;подписку&gt;.</i>\n\n💵", text)
        self.assertIn("<b>Бот для магазина</b>\n\n💵", card.format_order(row()))  # older rows have no such column

    def test_bid_form_values_and_offers(self):
        tasks = '[["Каркас бота и меню", 2000], ["Оплата и подписка", 3000]]'
        text = card.format_order(row(offers=39, form_price=5000, form_days=7, form_note="базовый пакет за бюджет заказчика",
                                     form_title="Подключение оплаты к боту", form_tasks=tasks))
        self.assertIn("📨 предложений 39", text)
        self.assertIn("📝 <b>В форму Kwork:</b> стоимость 5 000 ₽ · срок 7 дн. <i>(базовый пакет за бюджет заказчика)</i>", text)
        self.assertIn("🏷 Название заказа: <code>Подключение оплаты к боту</code>", text)
        self.assertIn("💳 Оплата: по мере выполнения задач\n1. Каркас бота и меню · 2 000 ₽\n2. Оплата и подписка · 3 000 ₽", text)
        self.assertIn("💳 Оплата: целиком", card.format_order(row(form_price=1500, form_tasks="")))
        self.assertNotIn("В форму", card.format_order(row()))  # older rows have no such columns

    def test_outside_text_is_escaped(self):
        text = card.format_order(row(title="<b>x</b> & <script>", bid="a < b", flag="<i>", reason="1 < 2"))
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;", text)
        self.assertIn("<pre>a &lt; b</pre>", text)

    def test_empty_fields_leave_no_gaps_or_labels(self):
        text = card.format_order(row(budget=None, days=None, customer="", price_min=None, hidden="", question="", flag="", attach_note="", kind=""))
        self.assertIn("💵 бюджет не указан", text)
        for label in ("Вилка", "Может понадобиться", "Вопрос заказчику", "Внимание", "Файлы заказчика"):
            self.assertNotIn(label, text)

    def test_warning_and_files_and_returned(self):
        text = card.format_order(row(flag="уберите ссылку", attach_note="a.docx: проверен антивирусом, прочитан"), returned=True)
        self.assertIn("⚠️ <b>Внимание:</b> уберите ссылку", text)
        self.assertIn("📎 <b>Файлы заказчика:</b> a.docx", text)
        self.assertTrue(text.startswith("↩️"))


if __name__ == "__main__":
    unittest.main()


class LongCardTests(unittest.TestCase):
    def test_questions_are_not_on_the_card(self):
        text = card.format_order(row(question="Какая соцсеть?\nНужна ли оплата?"))
        self.assertNotIn("Какая соцсеть?", text)  # the bid asks them itself

    def test_too_long_card_drops_extras_but_keeps_the_bid(self):
        bid = "Здравствуйте! " + "Подробный отклик. " * 200
        text = card.format_order(row(bid=bid, question="Вопрос один?\n" + "Длинный вопрос? " * 30))
        self.assertLessEqual(len(text), card.FIT_LIMIT + 400)
        self.assertNotIn("Вопрос", text.split("<pre>")[0])
        self.assertIn("<pre>" + bid.strip()[:30], text)
