"""Letters, messages and mails get one layout whatever the model wrote (or an old letter was saved with): the greeting on its own line,
one blank line between paragraphs, the links under a letter kept together. A long text is cut at a word with "…". Pure, no config."""
import unittest

from jobbot import cards
from jobbot.text import clip, tidy_paragraphs


class ParagraphTests(unittest.TestCase):
    def test_every_shape_gives_the_same_layout(self):
        want = "Здравствуйте!\n\nПервый абзац.\n\nВторой абзац.\n\nБуду рад обсудить."
        for raw in ("Здравствуйте!\nПервый абзац.\nВторой абзац.\nБуду рад обсудить.",            # single line breaks
                    "Здравствуйте!\n\nПервый абзац.\n\nВторой абзац.\n\nБуду рад обсудить.",       # already right
                    "Здравствуйте!\n\n\n\nПервый абзац.\n \nВторой абзац.\r\nБуду рад обсудить.\n",  # extra blank lines, spaces, CRLF
                    ):
            self.assertEqual(tidy_paragraphs(raw), want, repr(raw))

    def test_greeting_on_the_same_line_is_split_off(self):
        self.assertEqual(tidy_paragraphs("Здравствуйте! Пишу по вакансии Flutter. Подскажите, она актуальна?"),
                         "Здравствуйте!\n\nПишу по вакансии Flutter. Подскажите, она актуальна?")
        self.assertEqual(tidy_paragraphs("Анна, здравствуйте! Пишу вам."), "Анна, здравствуйте!\n\nПишу вам.")

    def test_text_without_a_greeting_and_empty_text(self):
        self.assertEqual(tidy_paragraphs("Добрый день. Текст.\nЕщё строка."), "Добрый день. Текст.\n\nЕщё строка.")
        self.assertEqual(tidy_paragraphs("Здравствуйте!"), "Здравствуйте!")
        self.assertEqual(tidy_paragraphs("  \n "), "")
        self.assertEqual(tidy_paragraphs(None), "")

    def test_the_links_under_a_letter_stay_together(self):
        raw = "Здравствуйте!\nТекст.\n\nПортфолио: https://github.com/x\nTelegram: https://t.me/x\nWhatsApp: https://wa.me/y"
        self.assertEqual(tidy_paragraphs(raw), "Здравствуйте!\n\nТекст.\n\nПортфолио: https://github.com/x\nTelegram: https://t.me/x\nWhatsApp: https://wa.me/y")

    def test_stored_old_letters_are_shown_in_the_same_layout(self):
        row = {"letter": "Здравствуйте!\nЗаинтересовала вакансия.\nОпыт с Flutter.\nБуду рад обсудить."}
        self.assertEqual(cards.vacancy_texts(row), ["Здравствуйте!\n\nЗаинтересовала вакансия.\n\nОпыт с Flutter.\n\nБуду рад обсудить."])
        self.assertEqual(cards.telegram_post_texts({"letter": "Здравствуйте! Пишу по вакансии."}), ["Здравствуйте!\n\nПишу по вакансии."])
        mail = "Добрый день!\n\nТекст.\n\nС уважением,\nЮрий\nTelegram: https://t.me/x"
        target = {"pitch": "Анна, здравствуйте! Пишу вам.", "mail_pitch": mail}
        self.assertEqual(cards.target_texts(target), ["Анна, здравствуйте!\n\nПишу вам.", mail])  # the mail keeps its signature lines as saved
        self.assertEqual(cards.vacancy_texts({"letter": "Текст."}, "Город: Москва\nЗарплата: 100"), ["Текст.", "Город: Москва\nЗарплата: 100"])


class ClipTests(unittest.TestCase):
    def test_short_text_is_not_touched(self):
        self.assertEqual(clip("Короткий текст", 50), "Короткий текст")

    def test_cut_at_a_word_with_an_ellipsis(self):
        text = "исправление ошибок; участие в обсуждении технических решений и планировании"
        out = clip(text, 52)
        self.assertEqual(out, "исправление ошибок; участие в обсуждении технических…")
        self.assertEqual(clip(text, 35), "исправление ошибок; участие в…")  # the cut falls inside "обсуждении": the half word is dropped
        self.assertEqual(clip(text, 40), "исправление ошибок; участие в обсуждении…")  # a word that ends exactly at the limit stays

    def test_a_single_long_word_is_still_cut(self):
        self.assertEqual(clip("а" * 30, 10), "а" * 10 + "…")

    def test_channel_post_card_shows_a_cut_with_an_ellipsis_not_half_a_word(self):
        post = "Ищем Flutter-разработчика. " * 5 + "участие в обсуждении технических решений"
        old = post[:500] if len(post) >= 500 else (post + " слово") * 30
        old = old[:500]  # how older posts were saved: cut at exactly 500 characters
        row = {"employer": "jobs", "name": "Flutter", "reason": "", "issue": "", "flag": "", "fit": "yes", "snippet": old, "letter": "Здравствуйте!", "url": "u"}
        text = cards.telegram_post(row, "стек", "")
        self.assertIn("…", text)
        self.assertNotIn(old, text)  # the half-word tail is not shown
        long_row = {**row, "snippet": "слово " * 400}
        shown = cards.telegram_post(long_row, "стек", "").split("💬 <b>Пост:</b> ")[1].split("\n")[0]
        self.assertTrue(shown.endswith("слово…") and len(shown) <= cards.POST_SHOWN + 1)


if __name__ == "__main__":
    unittest.main()
