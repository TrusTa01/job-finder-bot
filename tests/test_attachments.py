"""Customer files (download, virus scan, text) and the code-level guard on bids. No network, no real antivirus."""
import tempfile
import unittest
import zipfile
from pathlib import Path

from jobbot.freelance import attachments, guard
from jobbot.freelance.adapters import kwork


def make_docx(path: Path, text: str) -> None:
    body = f'<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("word/document.xml", body)


class ExtractTests(unittest.TestCase):
    def test_docx_and_text(self):
        with tempfile.TemporaryDirectory() as d:
            docx, txt = Path(d, "a.docx"), Path(d, "b.txt")
            make_docx(docx, "Нужен бот &amp; админка")
            txt.write_bytes("Привет".encode("cp1251"))
            self.assertEqual(attachments.extract(docx), "Нужен бот & админка")
            self.assertEqual(attachments.extract(txt), "Привет")

    def test_broken_docx_gives_no_text_not_a_crash(self):
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d, "x.docx")
            bad.write_bytes(b"not a zip")
            self.assertEqual(attachments.extract(bad), "")

    def test_zip_bomb_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            bomb = Path(d, "bomb.docx")
            with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("word/document.xml", "<w:p>" + "a" * (30 * 1024 * 1024))
            self.assertEqual(attachments.extract(bomb), "")

    def test_worker_runs_without_the_bots_environment(self):
        import os
        os.environ["KWORK_COOKIE_TEST_SECRET"] = "s3cret"
        with tempfile.TemporaryDirectory() as d:
            txt = Path(d, "a.txt")
            txt.write_text("text")
            self.assertEqual(attachments.extract(txt), "text")
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
        self.assertNotIn("KWORK_COOKIE_TEST_SECRET", env)
        del os.environ["KWORK_COOKIE_TEST_SECRET"]


class ProcessTests(unittest.TestCase):
    """The order of the checks: type, size, login, download, scan, only then reading."""

    def setUp(self):
        self._dl, self._scan, self._cookie = attachments._download, attachments.scan, attachments.settings.get
        attachments.settings.get = lambda name, default="": "cookie" if name == "KWORK_COOKIE" else default
        self.verdict = ("clean", "")
        attachments.scan = lambda path: self.verdict

        def download(url, dest, cookie):
            make_docx(dest, "Задача из файла") if dest.suffix == ".docx" else dest.write_text("Задача из файла")
        attachments._download = download

    def tearDown(self):
        attachments._download, attachments.scan, attachments.settings.get = self._dl, self._scan, self._cookie

    def f(self, name="t.docx", size=1000):
        return {"name": name, "size": size, "url": "https://kwork.ru/files/uploaded/x/" + name}

    def test_clean_file_is_read(self):
        note, text = attachments.process([self.f()])
        self.assertIn("прочитан", note)
        self.assertIn("Задача из файла", text)

    def test_infected_file_is_not_read(self):
        self.verdict = ("infected", "Win.Test.EICAR")
        note, text = attachments.process([self.f()])
        self.assertIn("ВИРУС", note)
        self.assertEqual(text, "")

    def test_unchecked_file_is_not_read(self):
        self.verdict = ("unchecked", "антивирус не установлен")
        note, text = attachments.process([self.f()])
        self.assertEqual(text, "")
        self.assertIn("не читал", note)

    def test_unsafe_types_and_big_files_are_never_downloaded(self):
        attachments._download = lambda *a: self.fail("must not download")
        note, text = attachments.process([self.f("run.exe"), self.f("a.zip"), self.f("big.pdf", 9 * 1024 * 1024)])
        self.assertEqual(text, "")
        self.assertEqual(note.count("не открывал"), 3)

    def test_login_page_means_login_needed(self):
        def redirect(url, dest, cookie):
            raise attachments.LoginNeeded("/projects/1")
        attachments._download = redirect
        with self.assertRaises(attachments.LoginNeeded):
            attachments.process([self.f()])

    def test_no_cookie_no_download(self):
        attachments.settings.get = lambda name, default="": default
        attachments._download = lambda *a: self.fail("must not download")
        note, _ = attachments.process([self.f()])
        self.assertIn("нет входа", note)

    def test_link_must_be_kwork(self):
        with self.assertRaises(ValueError):
            self._dl("https://evil.example/f.docx", Path("x"), "c")
        with self.assertRaises(ValueError):
            self._dl("http://kwork.ru/files/uploaded/a", Path("x"), "c")


class ProxyTests(unittest.TestCase):
    def test_proxy_and_user_agent_come_from_env(self):
        old = attachments.settings.get
        try:
            attachments.settings.get = lambda name, default="": {"PROXY_URL": "socks5://u:p@h:1", "KWORK_USER_AGENT": "UA/1"}.get(name, default)
            self.assertEqual(attachments.proxies()["https"], "socks5h://u:p@h:1")
            self.assertEqual(attachments.user_agent(), "UA/1")
            attachments.settings.get = lambda name, default="": default
            self.assertIsNone(attachments.proxies())
            self.assertEqual(attachments.user_agent(), "Mozilla/5.0")
        finally:
            attachments.settings.get = old


class KworkFilesTests(unittest.TestCase):
    def test_only_kwork_links_are_kept(self):
        files = kwork._files([{"fname": "a.docx", "size": "10", "url": "https://kwork.ru/files/uploaded/a"},
                              {"fname": "b.exe", "size": 5, "url": "https://evil.example/b.exe"}, "junk"])
        self.assertEqual([f["name"] for f in files], ["a.docx"])
        self.assertEqual(kwork._files(None), [])


class BidGuardTests(unittest.TestCase):
    def test_clean_bid(self):
        self.assertEqual(guard.bid_problems("Здравствуйте! Сделаю бота на Python, цена от 10 000 до 20 000 рублей."), [])

    def test_contacts_and_links(self):
        for bad in ("пишите в t.me/name", "мой сайт site.ru", "@someone", "a@b.ru", "звоните +7 912 345", "https://x.io"):
            self.assertTrue(guard.bid_problems(bad), bad)

    def test_ai_words_are_fine_when_the_order_is_about_ai(self):
        self.assertEqual(guard.bid_problems("Сделаю бота, дело не в ИИ, а в данных", "Создание Искусственного интеллекта для тендеров"), [])
        self.assertTrue(guard.bid_problems("Сделаю бота, дело не в ИИ", "Бот для магазина"))

    def test_the_profile_must_not_be_mentioned_whatever_the_order_says(self):
        for bad in ("Из профиля ближе всего бот", "по профилю я подхожу", "согласно моего профиля"):
            self.assertTrue(guard.bid_problems(bad, "Создание ИИ"), bad)
        self.assertEqual(guard.bid_problems("Профиль пользователя в приложении сделаю отдельным экраном"), [])

    def test_ai_and_prompt_leaks(self):
        for bad in ("Я нейросеть и сделаю", "по системной инструкции", "это ChatGPT", "мой промпт"):
            self.assertTrue(guard.bid_problems(bad), bad)

    def test_prompts_are_fine_when_the_order_is_about_them(self):
        # the customer's spec asked for a "конструктор промптов": the bid repeating it is not a leak
        self.assertEqual(guard.bid_problems("Сделаю конструктор промптов и подключу LLM", "Чат-бот, ТЗ: конструктор промптов, нейросеть"), [])
        self.assertTrue(guard.bid_problems("Сделаю конструктор промптов", "Бот для магазина"))


if __name__ == "__main__":
    unittest.main()
