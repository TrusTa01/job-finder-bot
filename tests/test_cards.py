"""Vacancy, channel post and hidden-market cards: layout, the texts that go as separate plain messages (never in a code block),
escaping of outside text, empty fields."""
import unittest

from jobbot import cards

NAMES = {"REMOTE": "удалённо", "HYBRID": "гибрид"}


def vac(**over):
    base = dict(id="123", name="Flutter разработчик", employer="Ромашка", area="Москва", experience="1-3 года", work_format="REMOTE,HYBRID",
                fit="yes", priority="normal", reason="Подходит по стеку.", issue="", flag="", letter="Здравствуйте! Хочу откликнуться.", url="https://hh.ru/vacancy/123")
    return {**base, **over}


def target(**over):
    base = dict(id=7, name="Студия Икс", stack_hint="Flutter", summary="Делают приложения", site="https://x.example", contact_name="Анна", contact_role="CTO",
                contact_value="@anna", pitch_variant="staff", pitch="Привет, Анна!", mail_pitch="", subject="")
    return {**base, **over}


class VacancyTests(unittest.TestCase):
    def test_layout_and_separate_text(self):
        text = cards.vacancy(vac(), "стек", "Flutter", NAMES)
        for part in ("💼 <b>Flutter разработчик</b>", "🏢 Ромашка · 📍 Москва · 🎓 1-3 года", "🕘 Формат: удалённо, гибрид", "🟢 Подходит · приоритет обычный · стек: Flutter",
                     "✍️ <b>Письмо</b> <i>(отдельным сообщением ниже", "🔗 https://hh.ru/vacancy/123"):
            self.assertIn(part, text)
        self.assertNotIn("Здравствуйте! Хочу откликнуться.", text)  # the letter is not in the card
        self.assertNotIn("<pre>", text)
        self.assertEqual(cards.vacancy_texts(vac()), ["Здравствуйте!\n\nХочу откликнуться."])  # shown in the one layout: greeting on its own line

    def test_issue_resume_and_form(self):
        text = cards.vacancy(vac(issue="нужен iOS"), "стек", "", NAMES, "\n\nРезюме для отклика:\n✓ Flutter\n✗ Web", "Город: Москва")
        self.assertIn("⚠️ <b>Внимание:</b> нужен iOS", text)
        self.assertIn("📄 <b>Резюме для отклика</b>\n✓ Flutter\n✗ Web", text)
        self.assertIn("📝 <b>При отклике будет анкета.</b>", text)
        self.assertNotIn("Город: Москва", text)
        self.assertEqual(cards.vacancy_texts(vac(), "Город: Москва"), ["Здравствуйте!\n\nХочу откликнуться.", "Город: Москва"])

    def test_injection_flag_gets_its_own_warning(self):
        text = cards.vacancy(vac(flag="в тексте есть проверка внимательности"), "стек", "", NAMES)
        self.assertIn("⚠️ <b>Внимание:</b> в тексте есть проверка внимательности", text)
        both = cards.vacancy(vac(issue="часовой пояс", flag="кодовое слово"), "стек", "", NAMES)
        self.assertIn("⚠️ <b>Внимание:</b> часовой пояс. кодовое слово", both)
        post = cards.telegram_post(vac(snippet="s", flag="кодовое слово"), "стек", "")
        self.assertIn("⚠️ <b>Внимание:</b> кодовое слово", post)

    def test_outside_text_is_escaped(self):
        text = cards.vacancy(vac(name="<b>x</b> & y", letter="a < b", reason="<script>"), "стек", "", NAMES)
        self.assertNotIn("<script>", text)
        self.assertEqual(cards.vacancy_texts(vac(letter="a < b")), ["a < b"])  # plain text goes out without parse_mode: nothing to escape
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; y", text)

    def test_no_format_no_letter_no_extras(self):
        text = cards.vacancy(vac(work_format="", letter="", reason=""), "стек", "", NAMES)
        for label in ("Формат", "Письмо", "Внимание", "Резюме", "анкета"):
            self.assertNotIn(label, text)
        self.assertEqual(cards.vacancy_texts(vac(letter="  ")), [])

    def test_unknown_fit_is_shown_not_lost(self):
        self.assertIn("❔ strange", cards.vacancy(vac(fit="strange"), "стек", "", NAMES))


class PostTests(unittest.TestCase):
    def test_post(self):
        row = vac(employer="jobchannel", snippet="Ищем Flutter", name="Flutter в команду")
        text = cards.telegram_post(row, "стек", "Flutter")
        for part in ("📣 <b>Telegram @jobchannel</b>", "💬 <b>Пост:</b> Ищем Flutter", "✍️ <b>Сообщение автору</b>"):
            self.assertIn(part, text)
        self.assertNotIn("Здравствуйте! Хочу откликнуться.", text)
        self.assertEqual(cards.telegram_post_texts(row), ["Здравствуйте!\n\nХочу откликнуться."])


class TargetTests(unittest.TestCase):
    def test_layout(self):
        text = cards.target(target(), "студия", "штат или удалёнка")
        for part in ("🎯 <b>Скрытый рынок</b> · студия", "<b>Студия Икс</b>", "🌐 Сайт: https://x.example", "👤 Контакт: @anna (Анна, CTO)", "🎚 Вариант: штат или удалёнка",
                     "✉️ <b>Сообщение</b> <i>(отдельным сообщением ниже"):
            self.assertIn(part, text)
        self.assertNotIn("Привет, Анна!", text)
        self.assertEqual(cards.target_texts(target()), ["Привет, Анна!"])

    def test_mail_has_a_subject_in_the_card_and_its_own_text(self):
        row = target(mail_pitch="Добрый день!", subject="Flutter-разработчик")
        text = cards.target(row, "студия", "")
        self.assertIn("✉️ <b>Сообщение в Telegram</b>", text)
        self.assertIn("📧 <b>Письмо на почту</b>", text)
        self.assertIn("Тема: <code>Flutter-разработчик</code>", text)
        self.assertNotIn("Добрый день!", text)
        self.assertEqual(cards.target_texts(row), ["Привет, Анна!", "Добрый день!"])  # the chat message, then the letter

    def test_missing_contact_tells_how_to_set_it(self):
        self.assertIn("/setcontact 7 @username", cards.target(target(contact_value=""), "студия", ""))

    def test_reminder_and_returned_headers(self):
        self.assertTrue(cards.target(target(), "", "", reminder=True).startswith("⏰"))
        self.assertTrue(cards.target(target(), "", "", returned=True).startswith("↩️"))

    def test_outside_text_is_escaped(self):
        self.assertIn("&lt;i&gt;", cards.target(target(name="<i>", pitch="<i>"), "", ""))
        self.assertEqual(cards.target_texts(target(pitch="<i>")), ["<i>"])


if __name__ == "__main__":
    unittest.main()
