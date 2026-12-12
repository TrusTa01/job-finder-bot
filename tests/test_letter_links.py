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

    def test_pitch_offers_the_portfolio(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://github.com/x"]}):
            self.assertEqual(llm.portfolio_line(), "Если интересно, вот моё портфолио: https://github.com/x")
        with mock.patch.dict(llm.CFG, {"letter_links": ["https://bare.example"]}):
            self.assertEqual(llm.portfolio_line(), "Если интересно, вот моё портфолио: https://bare.example")
        with mock.patch.dict(llm.CFG, {"letter_links": []}):
            self.assertEqual(llm.portfolio_line(), "")

    def test_portfolio_label_phrase_is_kept(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Вот моё креативное портфолио: https://f.example"]}):
            self.assertEqual(llm.portfolio_line(), "Если интересно, вот моё креативное портфолио: https://f.example")
            self.assertEqual(llm.with_links("Здравствуйте!"), "Здравствуйте!\n\nВот моё креативное портфолио: https://f.example")

    def test_pitch_gives_the_resume_too(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://p.example", "Резюме: https://cv.example"]}):
            self.assertEqual((llm.portfolio_url(), llm.resume_url()), ("https://p.example", "https://cv.example"))
            self.assertEqual(llm.portfolio_line(), "Если интересно, вот моё портфолио: https://p.example\nРезюме: https://cv.example")
        with mock.patch.dict(llm.CFG, {"letter_links": ["Резюме: https://cv.example"]}):  # the resume alone is not taken for the portfolio
            self.assertEqual(llm.portfolio_line(), "Если интересно, вот моё резюме: https://cv.example")

    def test_vacancy_letter_has_no_resume_link(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://p.example", "Резюме: https://cv.example"], "letter_contacts": []}):
            self.assertEqual(llm.with_links("Текст."), "Текст.\n\nПортфолио: https://p.example")  # the application already carries the resume
            self.assertEqual(llm.link_labels(), ["Портфолио"])

    def test_email_signature_does_not_repeat_the_resume(self):
        from jobbot import llm
        from jobbot.outreach import conf
        sig = ["Юрий", "Портфолио: https://p.example", "Резюме: https://cv.example"]
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://p.example", "Резюме: https://cv.example"]}), \
                mock.patch.object(conf, "signature_lines", return_value=sig):
            out = conf.signed("Текст.")
        self.assertEqual(out, "Текст.\n\nЕсли интересно, вот моё портфолио: https://p.example\nРезюме: https://cv.example\n\nС уважением,\nЮрий")

    def test_direct_message_gets_only_the_offer(self):
        from jobbot import llm
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://a.example"], "letter_contacts": ["Telegram: https://t.me/x"]}), \
                mock.patch.object(llm, "_post", return_value=({"letter": "Здравствуйте! Текст."}, {})), mock.patch.object(llm, "_cost", return_value=(0, 0, 0.0)):
            dm, _ = llm.write_letter("профиль", {"name": "v"}, "описание", "", direct_message=True)
            letter, _ = llm.write_letter("профиль", {"name": "v"}, "описание", "")
        self.assertEqual(dm, "Здравствуйте!\n\nТекст.\n\nЕсли интересно, вот моё портфолио: https://a.example")
        self.assertEqual(letter, "Здравствуйте!\n\nТекст.\n\nПортфолио: https://a.example\nTelegram: https://t.me/x")

    def test_email_letter_gets_the_offer_and_no_duplicate_portfolio_line(self):
        from jobbot import llm
        from jobbot.outreach import conf
        sig = ["Юрий", "Telegram: https://t.me/x", "Портфолио: https://github.com/x", "https://other.example"]
        with mock.patch.dict(llm.CFG, {"letter_links": ["Портфолио: https://github.com/x"]}), mock.patch.object(conf, "signature_lines", return_value=sig):
            out = conf.signed("Текст.")
        self.assertEqual(out, "Текст.\n\nЕсли интересно, вот моё портфолио: https://github.com/x\n\nС уважением,\nЮрий\nTelegram: https://t.me/x\nhttps://other.example")
        with mock.patch.dict(llm.CFG, {"letter_links": []}), mock.patch.object(conf, "signature_lines", return_value=sig):
            self.assertEqual(conf.signed("Текст."), "Текст.\n\nС уважением,\n" + "\n".join(sig))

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
