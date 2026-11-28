import unittest
from unittest.mock import Mock

from edupage_api import Edupage
from edupage_api.exceptions import MissingDataException, RequestError
from edupage_api.news import News

RSS_SAMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Example School</title>
    <link>https://example.edupage.org/</link>
    <description>News</description>
    <language>en</language>
    <item>
      <title>Winter events</title>
      <link>https://example.edupage.org/news/?newid=3#news-3</link>
      <description>Invitations to winter events.</description>
      <pubDate>Mon, 18 Jul 2022 15:46:30 GMT</pubDate>
      <category>AUTO3</category>
    </item>
    <item>
      <title>Substitutions</title>
      <link>https://example.edupage.org/news/?newid=2</link>
      <description><![CDATA[<p>No substitutions in 30 days.</p>]]></description>
      <pubDate>Tue, 19 Jul 2022 10:00:00 GMT</pubDate>
    </item>
  </channel>
</rss>
"""

ARTICLE_SAMPLE = """
<html><body>
  <div class="newsItem" id="news-42">
    <h1 class="news-title">Trip to Prague</h1>
    <span class="news-author">Mgr. Nováková</span>
    <span class="news-date">2026-09-01 08:00:00</span>
    <div class="news-content">
      We visited the castle and the old town.
    </div>
  </div>
</body></html>
"""


class NewsFeedTests(unittest.TestCase):
    def test_parse_feed_reads_ids_titles_and_dates(self):
        items = News.parse_feed(RSS_SAMPLE)

        self.assertEqual(len(items), 2)
        self.assertEqual(items[0].news_id, 3)
        self.assertEqual(items[0].title, "Winter events")
        self.assertEqual(items[0].description, "Invitations to winter events.")
        self.assertEqual(items[0].published.year, 2022)
        self.assertEqual(items[0].category, "AUTO3")
        self.assertEqual(items[1].news_id, 2)
        self.assertEqual(items[1].description, "<p>No substitutions in 30 days.</p>")

    def test_limit_returns_the_first_items(self):
        self.assertEqual([item.news_id for item in News.parse_feed(RSS_SAMPLE, 1)], [3])

    def test_invalid_xml_raises_missing_data(self):
        with self.assertRaises(MissingDataException):
            News.parse_feed("not xml")

    def test_get_news_uses_rss_endpoint(self):
        api = Edupage()
        api.is_logged_in = True
        api.subdomain = "example"
        api.session = Mock()
        api.session.get.return_value.status_code = 200
        api.session.get.return_value.content = RSS_SAMPLE.encode()

        items = api.get_news(limit=1)

        api.session.get.assert_called_once_with(
            "https://example.edupage.org/rss/news"
        )
        self.assertEqual(len(items), 1)

    def test_get_news_reports_http_errors(self):
        api = Edupage()
        api.is_logged_in = True
        api.subdomain = "example"
        api.session = Mock()
        api.session.get.return_value.status_code = 500

        with self.assertRaises(RequestError):
            api.get_news()


class NewsArticleTests(unittest.TestCase):
    def test_parse_article_extracts_container(self):
        article = News.parse_article(
            ARTICLE_SAMPLE, 42, "https://example.edupage.org/news/?newid=42"
        )

        self.assertEqual(article.news_id, 42)
        self.assertEqual(article.title, "Trip to Prague")
        self.assertEqual(article.author, "Mgr. Nováková")
        self.assertIn("We visited the castle", article.text)
        self.assertIsNotNone(article.published)

    def test_parse_article_falls_back_to_the_page_body(self):
        article = News.parse_article(
            "<html><body><p>Just a body.</p></body></html>", 7
        )

        self.assertEqual(article.news_id, 7)
        self.assertIn("Just a body.", article.text)

    def test_get_news_item_rejects_invalid_id(self):
        api = Edupage()
        api.is_logged_in = True
        api.subdomain = "example"
        api.session = Mock()

        with self.assertRaises(MissingDataException):
            api.get_news_item("not-an-id")

    def test_get_news_item_detects_login_redirect(self):
        api = Edupage()
        api.is_logged_in = True
        api.subdomain = "example"
        api.session = Mock()
        api.session.get.return_value.status_code = 200
        api.session.get.return_value.url = "https://example.edupage.org/login/"
        api.session.get.return_value.text = ARTICLE_SAMPLE

        with self.assertRaises(MissingDataException):
            api.get_news_item(42)

    def test_get_news_item_returns_article(self):
        api = Edupage()
        api.is_logged_in = True
        api.subdomain = "example"
        api.session = Mock()
        api.session.get.return_value.status_code = 200
        api.session.get.return_value.url = (
            "https://example.edupage.org/news/?newid=42"
        )
        api.session.get.return_value.text = ARTICLE_SAMPLE

        article = api.get_news_item(42)

        self.assertEqual(article.title, "Trip to Prague")
        self.assertEqual(article.news_id, 42)


if __name__ == "__main__":
    unittest.main()