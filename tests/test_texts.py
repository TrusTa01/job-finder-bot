"""The letter, the message and the mail go under their card as plain messages (no code block), and go away with the card.
Needs config.yaml because jobbot.notify reads it, so it is skipped without one. Telegram is replaced by a recorder."""
import sqlite3
import unittest
from pathlib import Path
from unittest import mock

HAS_CONFIG = (Path(__file__).resolve().parent.parent / "config.yaml").exists()


def db():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
    return conn


class Telegram:
    """Records what is sent and deleted; message ids count up from 100."""
    def __init__(self):
        self.sent, self.deleted, self.next_id = [], [], 100

    def send_card(self, text, vacancy_id=None, markup=None, parse_mode=None):
        self.next_id += 1
        self.sent.append((self.next_id, text, parse_mode, markup))
        return self.next_id

    def call_api(self, method, payload):
        if method == "deleteMessage":
            self.deleted.append(payload["message_id"])
        return {"ok": True}


@unittest.skipUnless(HAS_CONFIG, "needs config.yaml")
class TextsTests(unittest.TestCase):
    def setUp(self):
        from jobbot import notify
        self.notify, self.tg, self.db = notify, Telegram(), db()
        self.addCleanup(self.db.close)
        for name in ("send_card", "call_api"):
            patcher = mock.patch.object(notify, name, getattr(self.tg, name))
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_texts_go_plain_without_buttons_and_are_remembered(self):
        self.notify.send_texts(self.db, 50, ["Письмо", "  ", "Ответы анкеты"])
        self.assertEqual([(t, p) for _, t, p, _ in self.tg.sent], [("Письмо", None), ("Ответы анкеты", None)])  # no parse_mode, blank skipped
        self.assertTrue(all(m == self.notify.NO_BUTTONS for *_, m in self.tg.sent))
        self.assertTrue(self.notify.has_texts(self.db, 50))

    def test_dropping_the_card_deletes_its_texts_once(self):
        self.notify.send_texts(self.db, 50, ["a", "b"])
        self.notify.drop_texts(self.db, 50)
        self.assertEqual(self.tg.deleted, [101, 102])
        self.notify.drop_texts(self.db, 50)
        self.assertEqual(self.tg.deleted, [101, 102])  # nothing is deleted twice
        self.assertFalse(self.notify.has_texts(self.db, 50))

    def test_no_card_no_texts(self):
        self.notify.send_texts(self.db, None, ["a"])
        self.notify.drop_texts(self.db, None)
        self.assertEqual((self.tg.sent, self.tg.deleted), ([], []))

    def test_vacancy_card_then_its_texts(self):
        row = dict(id="123", name="Flutter", employer="X", area="Москва", experience="1-3 года", work_format="", fit="yes", priority="normal", reason="",
                   issue="", flag="", letter="Здравствуйте!", url="https://hh.ru/vacancy/123", has_test=0, stack="flutter", snippet="")
        card_id = self.notify.send_vacancy(self.db, row, prefix="🔄 ")
        self.assertEqual(card_id, 101)
        (_, card, mode, _), (_, text, text_mode, _) = self.tg.sent
        self.assertEqual(mode, "HTML")
        self.assertTrue(card.startswith("🔄 💼"))
        self.assertNotIn("Здравствуйте!", card)
        self.assertEqual((text, text_mode), ("Здравствуйте!", None))
        self.notify.drop_texts(self.db, card_id)
        self.assertEqual(self.tg.deleted, [102])

    def test_target_card_then_chat_message_and_mail(self):
        row = dict(id=7, name="Студия", kind="studio", stack_hint="", summary="", site="x", contact_name="", contact_role="", contact_value="@a",
                   pitch_variant="staff", pitch="Привет!", mail_pitch="Добрый день!", subject="Тема")
        card_id = self.notify.send_target(self.db, row, self.notify.target_markup(7), prefix="↩️ ", returned=True)
        self.assertEqual([t for _, t, _, _ in self.tg.sent][1:], ["Привет!", "Добрый день!"])
        self.assertIn("Тема: <code>Тема</code>", self.tg.sent[0][1])
        self.assertEqual(card_id, 101)

    def test_freelance_order_card_then_its_bid(self):
        row = dict(exchange="kwork", title="Бот", kind="bot", fit="yes", reason="", budget=8000, days=5, customer="", flag="", attach_note="", price_min=0,
                   price_max=0, hours_min=0, hours_max=0, hidden="", question="", bid="Здравствуйте! Сделаю.", url="https://kwork.ru/projects/1/view", id=3)
        card_id = self.notify.send_order(self.db, row, self.notify.order_markup(3, row["url"]))
        self.assertEqual([t for _, t, _, _ in self.tg.sent][1:], ["Здравствуйте! Сделаю."])
        self.assertNotIn("Сделаю", self.tg.sent[0][1])
        self.notify.drop_texts(self.db, card_id)
        self.assertEqual(self.tg.deleted, [102])


if __name__ == "__main__":
    unittest.main()
