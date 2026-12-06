"""config.yaml `letter_links` go under a cover letter, added by code. Needs config.yaml because jobbot.llm reads it, so it is skipped without one."""
import unittest
from pathlib import Path
from unittest import mock

HAS_CONFIG = (Path(__file__).resolve().parent.parent / "config.yaml").exists()


@unittest.skipUnless(HAS_CONFIG, "needs config.yaml")
class LetterLinksTests(unittest.TestCase):
    def test_links_are_added_under_the_letter(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://a.example", " GitHub: https://github.com/x ", ""]}):
            self.assertEqual(llm.with_links("Здравствуйте!\n\nТекст.\n"), "Здравствуйте!\n\nТекст.\n\nПортфолио: https://a.example\nGitHub: https://github.com/x")

    def test_contacts_follow_the_links_and_are_not_named_to_the_model(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://a.example"], "letter_contacts": ["Telegram: https://t.me/x", "WhatsApp: https://wa.me/y"]}):
            self.assertEqual(llm.with_links("Текст."), "Текст.\n\nПортфолио: https://a.example\nTelegram: https://t.me/x\nWhatsApp: https://wa.me/y")
            self.assertEqual(llm.link_labels(), ["Портфолио"])

    def test_model_is_told_only_the_names(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://a.example", "GitHub: https://github.com/x", "https://bare.example"]}):
            self.assertEqual(llm.link_labels(), ["Портфолио", "GitHub"])
        with mock.patch.dict(llm.CFG, {"letter_links": []}):
            self.assertEqual(llm.link_labels(), [])

    def test_nothing_changes_without_links_or_text(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": []}):
            self.assertEqual(llm.with_links("Текст."), "Текст.")
        with mock.patch.dict(llm.CFG, {"letter_links": ["GitHub: https://github.com/x"]}):
            self.assertEqual(llm.with_links(""), "")
        with mock.patch.dict(llm.CFG, {}, clear=False):
            llm.CFG.pop("letter_links", None)
            self.assertEqual(llm.with_links("Текст."), "Текст.")


if __name__ == "__main__":
    unittest.main()
