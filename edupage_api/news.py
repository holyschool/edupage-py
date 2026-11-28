"""Read-only access to the EduPage news feed.

Two sources are used:

* ``/rss/news`` - the public RSS feed of the school's news page. It works even
  without an account and contains every published item's title, short
  description, link and date.
* ``/news/?newid=<id>`` - the authenticated page of a single news item, used to
  read the full article body.

Nothing in this module changes data on EduPage.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime

from edupage_api.exceptions import (
    MissingDataException,
    RequestError,
)
from edupage_api.htmlpage import parse_html
from edupage_api.module import Module, ModuleHelper

_NEWS_ID_PATTERNS = (
    re.compile(r"[?&]newid=(\d+)"),
    re.compile(r"#news-(\d+)"),
    re.compile(r"/news/(\d+)"),
)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None

    try:
        return parsedate_to_datetime(value)
    except (TypeError, ValueError):
        pass

    for date_format in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(value.strip(), date_format)
        except ValueError:
            continue

    return None


def _extract_news_id(*values: str | None) -> int | None:
    for value in values:
        if not value:
            continue

        for pattern in _NEWS_ID_PATTERNS:
            match = pattern.search(value)
            if match:
                try:
                    return int(match.group(1))
                except (TypeError, ValueError):
                    pass

    return None


@dataclass
class NewsItem:
    """A single entry of the school's news feed (``/rss/news``)."""

    news_id: int | None
    title: str
    description: str | None
    link: str | None
    published: datetime | None
    category: str | None
    raw: dict = field(default_factory=dict, repr=False)

    def get_url(self, edupage) -> str | None:
        """Return the absolute URL of the item, if the feed provides one."""

        if not self.link:
            return None

        if self.link.startswith("http"):
            return self.link

        return f"https://{edupage.subdomain}.edupage.org{self.link}"


@dataclass
class NewsArticle:
    """The full text of a single news item."""

    news_id: int | None
    title: str | None
    text: str
    url: str
    published: datetime | None = None
    author: str | None = None
    html: str | None = field(default=None, repr=False)


class News(Module):
    @ModuleHelper.logged_in
    def get_news(self, limit: int | None = None) -> list[NewsItem]:
        """Get the school's news feed from the public RSS endpoint.

        Args:
            limit (Optional[int]): Return at most this many items, newest first.

        Returns:
            list[NewsItem]: News items, newest first.
        """

        request_url = f"https://{self.edupage.subdomain}.edupage.org/rss/news"
        response = self.edupage.session.get(request_url)

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        return self.parse_feed(response.content, limit)

    @staticmethod
    def parse_feed(content: bytes | str, limit: int | None = None) -> list[NewsItem]:
        """Parse an RSS document returned by ``/rss/news``."""

        try:
            root = ET.fromstring(content)
        except ET.ParseError as error:
            raise MissingDataException(f"Invalid news feed: {error}") from error

        items = []
        for item in root.iter("item"):
            title = (item.findtext("title") or "").strip()
            description = item.findtext("description")
            link = item.findtext("link")
            published = _parse_date(item.findtext("pubDate"))
            category = item.findtext("category")

            items.append(
                NewsItem(
                    news_id=_extract_news_id(link, item.findtext("guid")),
                    title=title,
                    description=description.strip() if description else None,
                    link=link.strip() if link else None,
                    published=published,
                    category=category,
                    raw={
                        "title": title,
                        "link": link,
                        "description": description,
                        "pubDate": item.findtext("pubDate"),
                        "category": category,
                    },
                )
            )

        if limit is not None:
            items = items[:limit]

        return items

    @ModuleHelper.logged_in
    def get_news_item(self, news_id: int | str) -> NewsArticle:
        """Get a single news item, including its full text.

        The article body is read from the authenticated news page. EduPage
        changes that markup from time to time, so the extractor looks for the
        item's ``id``/``newsItem`` container and falls back to the page body.

        Args:
            news_id (Union[int, str]): The ``news_id`` from a :class:`NewsItem`.

        Returns:
            NewsArticle: The article body and metadata.
        """

        try:
            news_id_int = int(news_id)
        except (TypeError, ValueError):
            news_id_int = None

        if news_id_int is None:
            raise MissingDataException(f"Invalid news id: {news_id!r}")

        request_url = (
            f"https://{self.edupage.subdomain}.edupage.org/"
            f"news/?newid={news_id_int}"
        )
        response = self.edupage.session.get(request_url)

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in response.url:
            raise MissingDataException(
                "EduPage redirected the news request to the login page."
            )

        return self.parse_article(response.text, news_id_int, response.url)

    @staticmethod
    def parse_article(
        document: str, news_id: int | None = None, url: str = ""
    ) -> NewsArticle:
        """Parse an authenticated news page into a :class:`NewsArticle`."""

        tree = parse_html(document)
        container = None

        if news_id is not None:
            container = tree.find(id=f"news-{news_id}")

        if container is None:
            container = tree.find(class_name="newsItem")

        if container is None:
            container = tree.find(class_name="news-item")

        if container is None:
            container = tree.find("article")

        scope = container or tree

        title_element = (
            scope.find(class_name="news-title")
            or scope.find(class_name="newsTitle")
            or scope.find("h1")
            or scope.find("h2")
        )
        title = title_element.text() if title_element is not None else None

        author_element = scope.find(class_name="news-author") or scope.find(
            class_name="newsAuthor"
        )
        author = author_element.text() if author_element is not None else None

        published_element = (
            scope.find(class_name="news-date")
            or scope.find(class_name="newsDate")
            or scope.find("time")
        )
        published = None
        if published_element is not None:
            published = _parse_date(
                published_element.get("datetime") or published_element.text()
            )

        body = (
            scope.find(class_name="news-content")
            or scope.find(class_name="newsContent")
            or scope.find(class_name="news-body")
            or scope
        )

        text = body.text()
        if not text:
            raise MissingDataException("EduPage did not return the news article.")

        return NewsArticle(
            news_id=news_id,
            title=title or None,
            text=text,
            url=url,
            published=published,
            author=author,
            html=document,
        )