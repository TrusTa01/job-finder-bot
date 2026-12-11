import sqlite3
import unittest
from unittest import mock

from jobbot.outreach import discover, targets, web


class WhatsAppLinksTest(unittest.TestCase):
    def test_link_forms(self):
        page = ('<a href="https://wa.me/79001234567">wa</a> <a href="https://api.whatsapp.com/send?phone=+79007654321&text=hi">x</a>'
                ' <a href="https://api.whatsapp.com/send/?text=hi&amp;phone=79005550000">y</a> <a href="https://wa.me/79001234567">again</a>')
        self.assertEqual(web.whatsapp_links(page),
                         ["https://wa.me/79001234567", "https://wa.me/79007654321", "https://wa.me/79005550000"])

    def test_no_number_no_link(self):
        self.assertEqual(web.whatsapp_links('<a href="https://wa.me/">wa</a> <a href="https://whatsapp.com/">x</a>'), [])


class WantsTest(unittest.TestCase):
    def test_whatsapp_and_mail_get_both_texts(self):
        self.assertEqual(targets.wants({"contact_channel": "whatsapp+email"}), (True, True))

    def test_mail_only(self):
        self.assertEqual(targets.wants({"contact_channel": "email"}), (False, True))


class AddCompanyTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE targets (id INTEGER PRIMARY KEY, key TEXT UNIQUE, name, kind, site, source, stack_hint, summary, "
                        "contact_name, contact_role, contact_channel, contact_value, status, first_seen)")

    def test_contacts_page_is_opened_even_when_home_has_mail(self):
        home = '<a href="mailto:info@studio.ru">info@studio.ru</a> <a href="/contacts/">Контакты</a>'
        contacts = '<a href="https://t.me/founder_name">tg</a> <a href="https://wa.me/79001234567">wa</a> sales@studio.ru'
        with mock.patch.object(web, "fetch", return_value=contacts) as fetch:
            stats = {"targets": 0}
            discover._add_company(self.db, "https://studio.ru/flutter", home, {"kind": "studio", "name": "Studio"}, "search", stats)
        fetch.assert_called_once_with("https://studio.ru/contacts/")
        row = self.db.execute("SELECT contact_channel, contact_value FROM targets").fetchone()
        self.assertEqual(row["contact_channel"], "telegram+whatsapp+email")
        self.assertEqual(row["contact_value"], "@founder_name; https://wa.me/79001234567; sales@studio.ru")

    def test_refresh_keeps_old_channel_and_puts_new_first(self):
        self.db.execute("INSERT INTO targets (id, key, name, site, contact_channel, contact_value, status) "
                        "VALUES (1, 'co:studio.ru', 'S', 'https://studio.ru/', 'email', 'info@studio.ru', 'notified')")
        with mock.patch.object(web, "fetch", return_value='<a href="https://wa.me/79001234567">wa</a>'):
            row = discover.refresh_contacts(self.db, self.db.execute("SELECT * FROM targets").fetchone())
        self.assertEqual((row["contact_channel"], row["contact_value"]), ("whatsapp+email", "https://wa.me/79001234567; info@studio.ru"))

    def test_refresh_leaves_row_when_site_is_down(self):
        self.db.execute("INSERT INTO targets (id, key, name, site, contact_channel, contact_value, status) "
                        "VALUES (1, 'co:studio.ru', 'S', 'https://studio.ru/', 'email', 'info@studio.ru', 'notified')")
        with mock.patch.object(web, "fetch", return_value=None):
            row = discover.refresh_contacts(self.db, self.db.execute("SELECT * FROM targets").fetchone())
        self.assertEqual(row["contact_value"], "info@studio.ru")


if __name__ == "__main__":
    unittest.main()
