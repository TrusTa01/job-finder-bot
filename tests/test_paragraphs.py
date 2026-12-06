"""Letters, messages and mails get one layout whatever the model wrote: the greeting on its own line, one blank line between paragraphs.
Needs config.yaml because jobbot.llm reads it, so it is skipped without one."""
import unittest
from pathlib import Path

HAS_CONFIG = (Path(__file__).resolve().parent.parent / "config.yaml").exists()


@unittest.skipUnless(HAS_CONFIG, "needs config.yaml")
class ParagraphTests(unittest.TestCase):
    def test_every_shape_gives_the_same_layout(self):
        from jobbot import llm
        want = "Здравствуйте!\n\nПервый абзац.\n\nВторой абзац.\n\nБуду рад обсудить."
        for raw in ("Здравствуйте!\nПервый абзац.\nВторой абзац.\nБуду рад обсудить.",            # single line breaks
                    "Здравствуйте!\n\nПервый абзац.\n\nВторой абзац.\n\nБуду рад обсудить.",       # already right
                    "Здравствуйте!\n\n\n\nПервый абзац.\n \nВторой абзац.\r\nБуду рад обсудить.\n",  # extra blank lines, spaces, CRLF
                    ):
            self.assertEqual(llm.tidy_paragraphs(raw), want, repr(raw))

    def test_greeting_on_the_same_line_is_split_off(self):
        from jobbot import llm
        self.assertEqual(llm.tidy_paragraphs("Здравствуйте! Пишу по вакансии Flutter. Подскажите, она актуальна?"),
                         "Здравствуйте!\n\nПишу по вакансии Flutter. Подскажите, она актуальна?")
        self.assertEqual(llm.tidy_paragraphs("Анна, здравствуйте! Пишу вам."), "Анна, здравствуйте!\n\nПишу вам.")

    def test_text_without_a_greeting_and_empty_text(self):
        from jobbot import llm
        self.assertEqual(llm.tidy_paragraphs("Добрый день. Текст.\nЕщё строка."), "Добрый день. Текст.\n\nЕщё строка.")
        self.assertEqual(llm.tidy_paragraphs("Здравствуйте!"), "Здравствуйте!")
        self.assertEqual(llm.tidy_paragraphs("  \n "), "")


if __name__ == "__main__":
    unittest.main()
