"""A reply that starts with «бот» is the owner's question about the card; any other reply is the employer's or the client's.
No network: Telegram and the model are mocked. Run: python -m unittest discover -s tests -t .
"""
import time
import unittest
from unittest import mock

from jobbot import explain, listener, llm, store
from jobbot.freelance import orders as forders
from jobbot.freelance.adapters import Order

CHAT = "1"


def reply(text, message_id, card_text="карточка"):
    return {"chat": {"id": 1}, "message_id": 500, "text": text,
            "reply_to_message": {"message_id": message_id, "text": card_text, "from": {"is_bot": True}}}


class OwnerQuestionTests(unittest.TestCase):
    def test_word_bot_at_the_start(self):
        self.assertEqual(explain.owner_question("Бот, почему тут Supabase?"), "почему тут Supabase?")
        self.assertEqual(explain.owner_question("  бот почему так"), "почему так")
        self.assertEqual(explain.owner_question("БОТ. Откуда React"), "Откуда React")
        self.assertEqual(explain.owner_question("бот"), "")

    def test_other_replies_are_not_for_the_bot(self):
        for text in ("Ботом будете делать?", "бот-помощник нужен?", "Почему вы выбрали такой стек?", "Сделаете бот?"):
            self.assertIsNone(explain.owner_question(text), text)


class ReplyRoutingTests(unittest.TestCase):
    def setUp(self):
        with mock.patch.object(store, "DB_PATH", ":memory:"):
            self.db = store.connect()
        self.addCleanup(self.db.close)
        now = int(time.time())
        order_id = forders.add(self.db, Order(key="kwork:1", exchange="kwork", title="Сайт записи", text="Нужен сайт записи",
                                              url="u", created=now, expires=now + 86400))
        forders.update(self.db, order_id, status="notified", message_id=10, bid="Соберу на React и Supabase",
                       research="у сервиса есть официальный API")
        self.db.execute("INSERT INTO vacancies (id, name, status, first_seen, letter, message_id) VALUES ('v1', 'Flutter dev', 'notified', ?, 'Мой отклик', 20)", (now,))
        self.db.execute("INSERT INTO targets (key, name, status, first_seen, pitch, message_id) VALUES ('t1', 'Студия', 'notified', ?, 'Здравствуйте, ищу проекты', 30)", (now,))
        self.db.commit()
        self.sent, self.calls = [], []
        self.answer = {"answer": "Этого нет ни в заказе, ни в профиле.", "items": [{"question": "Стек?", "answer": "Обсудим — позже"}]}
        for p in (mock.patch.object(listener.store, "connect", lambda: self.db),
                  mock.patch.object(listener, "_reply", lambda message, text, *a: self.sent.append(text)),
                  mock.patch.object(llm, "_post", self.post),
                  mock.patch.object(listener.candidates, "load_profile", lambda: "ПРОФИЛЬ-РАБОТА"),
                  mock.patch.object(explain.freelance_conf, "load_profile", lambda: "ПРОФИЛЬ-ФРИЛАНС"),
                  mock.patch.object(listener.hh, "load_cache", lambda: {"v1": "Описание вакансии"}),
                  mock.patch.object(listener, "ready_answers", lambda mask=False: "Телефон: [PHONE]")):
            p.start()
            self.addCleanup(p.stop)

    def post(self, model, effort, system, user, max_tokens=4000):
        self.calls.append((system, user))
        return self.answer, {}

    def ask(self, text, message_id, card_text="карточка"):
        listener._handle_message(reply(text, message_id, card_text), CHAT)
        return self.calls[-1] if self.calls else ("", "")

    def test_order_card_is_explained_from_the_freelance_materials(self):
        system, user = self.ask("Бот, почему Supabase?", 10)
        self.assertEqual(system, llm.EXPLAIN_SYSTEM)
        for part in ("ПРОФИЛЬ-ФРИЛАНС", "Нужен сайт записи", "Соберу на React и Supabase", "официальный API", "почему Supabase?"):
            self.assertIn(part, user)
        self.assertNotIn("ПРОФИЛЬ-РАБОТА", user)
        self.assertEqual(self.sent, ["Этого нет ни в заказе, ни в профиле."])

    def test_vacancy_card_is_explained_with_letter_and_description(self):
        _, user = self.ask("бот почему так написал", 20)
        for part in ("ПРОФИЛЬ-РАБОТА", "Мой отклик", "Описание вакансии"):
            self.assertIn(part, user)

    def test_target_card_is_explained_with_the_pitch(self):
        _, user = self.ask("бот почему так написал", 30)
        self.assertIn("Здравствуйте, ищу проекты", user)

    def test_unknown_card_is_explained_from_its_text(self):
        _, user = self.ask("бот что это", 999, "Текст какого-то сообщения")
        self.assertIn("Текст какого-то сообщения", user)

    def test_client_question_on_an_order_card_uses_the_freelance_profile(self):
        system, user = self.ask("Почему такой стек?", 10)
        self.assertNotEqual(system, llm.EXPLAIN_SYSTEM)
        self.assertIn("ПРОФИЛЬ-ФРИЛАНС", user)
        self.assertNotIn("ПРОФИЛЬ-РАБОТА", user)
        self.assertNotIn("[PHONE]", user)  # exchanges forbid contacts
        self.assertIn("Обсудим " + chr(0x2013) + " позже", self.sent[0])  # client texts use the medium dash

    def test_client_answer_with_a_link_is_flagged(self):
        self.answer = {"items": [{"question": "Примеры?", "answer": "Вот https://example.com"}]}
        self.ask("Покажите примеры", 10)
        self.assertIn("уберите это перед отправкой", self.sent[0])

    def test_vacancy_question_still_uses_the_job_profile(self):
        _, user = self.ask("Почему такой стек?", 20)
        self.assertIn("ПРОФИЛЬ-РАБОТА", user)
        self.assertIn("ВОПРОСЫ РАБОТОДАТЕЛЯ", user)

    def test_bare_word_asks_for_the_question(self):
        listener._handle_message(reply("бот", 10), CHAT)
        self.assertEqual(self.calls, [])
        self.assertIn("после слова", self.sent[0])


if __name__ == "__main__":
    unittest.main()
