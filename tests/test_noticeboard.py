import unittest
from datetime import date, datetime
from unittest.mock import patch

from edupage_api import Edupage
from edupage_api.noticeboard import NoticeboardPost
from edupage_api.timeline import EventType, TimelineEvent


def event(
    event_id,
    event_type,
    text="",
    timestamp=datetime(2026, 9, 1, 8, 0),
    data=None,
):
    return TimelineEvent(
        event_id=event_id,
        timestamp=timestamp,
        text=text,
        author="Example author",
        recipient="*",
        event_type=event_type,
        additional_data=data or {},
    )


class NoticeboardPostTests(unittest.TestCase):
    def test_title_and_kind_are_read_from_additional_data(self):
        post = NoticeboardPost.from_event(
            event(
                1,
                EventType.NEWS,
                "News on the website: Trip",
                data={"nazov": "Trip to Prague", "newid": 42},
            ),
            edupage=None,
        )

        self.assertEqual(post.title, "Trip to Prague")
        self.assertEqual(post.kind, "news")
        self.assertEqual(post.text, "News on the website: Trip")
        self.assertEqual(post.post_id, 1)

    def test_relative_links_are_made_absolute(self):
        api = Edupage()
        api.subdomain = "example"

        post = NoticeboardPost.from_event(
            event(2, EventType.NOTICEBOARD, data={"url": "/news/?newid=7"}),
            edupage=api,
        )

        self.assertEqual(post.url, "https://example.edupage.org/news/?newid=7")

    def test_newid_builds_a_news_url(self):
        api = Edupage()
        api.subdomain = "example"

        post = NoticeboardPost.from_event(
            event(3, EventType.ALBUM, data={"newid": 9}), edupage=api
        )

        self.assertEqual(post.url, "https://example.edupage.org/news/?newid=9")
        self.assertEqual(post.kind, "album")

    def test_post_without_data_keeps_the_event_text(self):
        post = NoticeboardPost.from_event(
            event(4, EventType.NOTICEBOARD, "Fire drill on Monday")
        )

        self.assertIsNone(post.title)
        self.assertEqual(post.text, "Fire drill on Monday")


class NoticeboardQueryTests(unittest.TestCase):
    def setUp(self):
        self.api = Edupage()
        self.api.is_logged_in = True
        self.api.subdomain = "example"

    def test_posts_are_filtered_and_sorted_newest_first(self):
        events = [
            event(1, EventType.NEWS, "Older", datetime(2026, 9, 1, 8, 0)),
            event(2, EventType.GRADE, "A grade", datetime(2026, 9, 3, 8, 0)),
            event(3, EventType.NOTICEBOARD, "Newer", datetime(2026, 9, 2, 8, 0)),
            event(4, EventType.ALBUM, "Album", datetime(2026, 9, 4, 8, 0)),
        ]

        with patch(
            "edupage_api.noticeboard.TimelineEvents.get_notifications",
            return_value=events,
        ):
            posts = self.api.get_noticeboard()

        self.assertEqual([post.post_id for post in posts], [4, 3, 1])

    def test_history_is_requested_when_a_start_date_is_given(self):
        with patch(
            "edupage_api.noticeboard.TimelineEvents.get_notifications_history",
            return_value=[event(5, EventType.NEWS)],
        ) as history:
            posts = self.api.get_noticeboard(date(2026, 9, 1))

        history.assert_called_once_with(date(2026, 9, 1))
        self.assertEqual([post.post_id for post in posts], [5])


if __name__ == "__main__":
    unittest.main()