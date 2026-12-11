"""Vacancy, channel post and hidden-market cards: layout, copy blocks, escaping of outside text, empty fields."""
import unittest

from jobbot import cards

NAMES = {"REMOTE": "удалённо", "HYBRID": "гибрид"}


def vac(**over):
    base = dict(id="123", name="Flutter разработчик", employer="Ромашка", area="Москва", experience="1-3 года", work_format="REMOTE,HYBRID",
                fit="yes", priority="normal", reason="Подходит по стеку.", issue="", flag="", letter="Здравствуйте! Хочу откликнуться.", url="https://hh.ru/vacancy/123")
    return {**base, **over}


def target(**over):
    base = dict(id=7, name="Студия Икс", stack_hint="Flutter", summary="Делают приложения", site="https://x.example", contact_name="Анна", contact_role="CTO",
                contact_channel="telegram", contact_value="@anna", pitch_variant="staff", pitch="Привет, Анна!", mail_pitch="", subject="")
    return {**base, **over}


class VacancyTests(unittest.TestCase):
    def test_layout_and_copy_block(self):
        text = cards.vacancy(vac(), "стек", "Flutter", NAMES)
        for part in ("💼 <b>Flutter разработчик</b>", "🏢 Ромашка · 📍 Москва · 🎓 1-3 года", "🕘 Формат: удалённо, гибрид", "🟢 Подходит · приоритет обычный · стек: Flutter",
                     "✍️ <b>Письмо</b>", "<pre>Здравствуйте!\n\nХочу откликнуться.</pre>", "🔗 https://hh.ru/vacancy/123"):
            self.assertIn(part, text)

    def test_issue_resume_and_form(self):
        text = cards.vacancy(vac(issue="нужен iOS"), "стек", "", NAMES, "\n\nРезюме для отклика:\n✓ Flutter\n✗ Web", "Город: Москва")
        self.assertIn("⚠️ <b>Внимание:</b> нужен iOS", text)
        self.assertIn("📄 <b>Резюме для отклика</b>\n✓ Flutter\n✗ Web", text)
        self.assertIn("📝 <b>При отклике будет анкета.</b>", text)
        self.assertIn("<pre>Город: Москва</pre>", text)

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
        self.assertIn("<pre>a &lt; b</pre>", text)
        self.assertIn("&lt;b&gt;x&lt;/b&gt; &amp; y", text)

    def test_no_format_no_letter_no_extras(self):
        text = cards.vacancy(vac(work_format="", letter="", reason=""), "стек", "", NAMES)
        for label in ("Формат", "Письмо", "Внимание", "Резюме", "анкета"):
            self.assertNotIn(label, text)

    def test_unknown_fit_is_shown_not_lost(self):
        self.assertIn("❔ strange", cards.vacancy(vac(fit="strange"), "стек", "", NAMES))


class PostTests(unittest.TestCase):
    def test_post(self):
        row = vac(employer="jobchannel", snippet="Ищем Flutter", name="Flutter в команду")
        text = cards.telegram_post(row, "стек", "Flutter")
        for part in ("📣 <b>Telegram @jobchannel</b>", "💬 <b>Пост:</b> Ищем Flutter", "✍️ <b>Сообщение автору</b>", "<pre>Здравствуйте!\n\nХочу откликнуться.</pre>"):
            self.assertIn(part, text)


class TargetTests(unittest.TestCase):
    def test_layout(self):
        text = cards.target(target(), "студия", "штат или удалёнка")
        for part in ("🎯 <b>Скрытый рынок</b> · студия", "<b>Студия Икс</b>", "🌐 Сайт: https://x.example", "👤 Контакт: @anna (Анна, CTO)", "🎚 Вариант: штат или удалёнка",
                     "✉️ <b>Сообщение</b>", "<pre>Привет, Анна!</pre>"):
            self.assertIn(part, text)

    def test_mail_has_a_subject_and_its_own_copy_block(self):
        text = cards.target(target(mail_pitch="Добрый день!", subject="Flutter-разработчик"), "студия", "")
        self.assertIn("✉️ <b>Сообщение в Telegram</b>", text)
        self.assertIn("📧 <b>Письмо на почту</b>", text)
        self.assertIn("Тема: <code>Flutter-разработчик</code>", text)
        self.assertIn("<pre>Добрый день!</pre>", text)

    def test_missing_contact_tells_how_to_set_it(self):
        self.assertIn("/setcontact 7 @username", cards.target(target(contact_value=""), "студия", ""))

    def test_reminder_and_returned_headers(self):
        self.assertTrue(cards.target(target(), "", "", reminder=True).startswith("⏰"))
        self.assertTrue(cards.target(target(), "", "", returned=True).startswith("↩️"))

    def test_outside_text_is_escaped(self):
        self.assertIn("&lt;i&gt;", cards.target(target(name="<i>", pitch="<i>"), "", ""))


if __name__ == "__main__":
    unittest.main()
