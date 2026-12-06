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
                     "💰 <b>Вилка:</b> 14 500 - 21 000 ₽", "• Админка", "• Хостинг и домен", "❓ <b>Вопрос заказчику:</b>", "✍️ <b>Предложение</b> <i>(отдельным сообщением ниже"):
            self.assertIn(part, text)
        self.assertNotIn("Сделаю бота", text)  # the bid is its own plain message
        self.assertNotIn("<pre>", text)
        self.assertEqual(card.order_texts(row()), ["Здравствуйте! Сделаю бота."])

    def test_outside_text_is_escaped(self):
        text = card.format_order(row(title="<b>x</b> & <script>", bid="a < b", flag="<i>", reason="1 < 2"))
        self.assertNotIn("<script>", text)
        self.assertIn("&lt;script&gt;", text)
        self.assertEqual(card.order_texts(row(bid="a < b")), ["a < b"])  # plain text goes out without parse_mode: nothing to escape
        self.assertEqual(card.order_texts(row(bid="  ")), [])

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
