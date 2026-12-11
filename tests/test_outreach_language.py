import unittest

from jobbot.outreach import conf, web


class RussianSiteTest(unittest.TestCase):
    def test_foreign_page_is_not_russian(self):
        self.assertFalse(web.russian("https://smartbrain.io/landing/hire-dart-developers-team",
                                     "Hire Dart developers team. Vetted engineers in 48 hours. Get a quote"))

    def test_russian_studio_full_of_tech_words(self):
        text = "Разработка на Flutter и Dart: iOS, Android, Web, Firebase, REST API, CI/CD, Figma, Jira, Kotlin, Swift"
        self.assertTrue(web.russian("https://itvolna.tech/flutter", text))

    def test_russian_domain_passes_whatever_the_text(self):
        self.assertTrue(web.russian("https://mediaten.ru/services/mobile-flutter", "Flutter mobile development"))

    def test_html_lang_ru_wins_over_latin_service_text(self):
        page = '<html lang="ru"><body>' + "menu widget cookie " * 500 + "Съёмка рилс</body></html>"
        self.assertTrue(web.russian("https://motylok.pro/syemka-reels", page))

    def test_cyrillic_title_is_enough(self):
        page = "<html><head><title>Монтаж видео на заказ</title></head><body>" + "slider button " * 500 + "</body></html>"
        self.assertTrue(web.russian("https://kotte.agency/montazh-video/", page))

    def test_english_page_with_lang_en(self):
        self.assertFalse(web.russian("https://dizzagency.com/smm", '<html lang="en-US"><title>SMM - Dizz</title>Social media marketing</html>'))

    def test_empty_page_is_left_to_the_llm(self):
        self.assertTrue(web.russian("https://example.io/", ""))

    def test_no_english_search_queries_by_default(self):
        for query in conf.DEFAULTS["search_queries"]:
            self.assertRegex(query, "[а-яё]", query)


if __name__ == "__main__":
    unittest.main()
