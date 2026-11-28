"""Read-only access to the school noticeboard (``nástenka``).

EduPage publishes noticeboard entries, news posts and new photo albums on the
timeline. This module turns those timeline events into :class:`NoticeboardPost`
objects; it never creates or changes anything.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable

from edupage_api.module import Module, ModuleHelper
from edupage_api.people import EduAccount
from edupage_api.timeline import EventType, TimelineEvent, TimelineEvents

#: Timeline event types that appear on the school noticeboard.
DEFAULT_NOTICEBOARD_TYPES: tuple[EventType, ...] = (
    EventType.NOTICEBOARD,
    EventType.NEWS,
    EventType.ALBUM,
)


def _first_text(mapping: dict, *keys: str) -> str | None:
    if not isinstance(mapping, dict):
        return None

    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()

    return None


@dataclass
class NoticeboardPost:
    """One entry of the school noticeboard."""

    post_id: int | None
    title: str | None
    text: str
    author: EduAccount | str | None
    published: datetime | None
    event_type: EventType | None
    url: str | None = None
    kind: str | None = None
    additional_data: dict = field(default_factory=dict, repr=False)
    event: TimelineEvent | None = field(default=None, repr=False)

    @staticmethod
    def from_event(event: TimelineEvent, edupage=None) -> NoticeboardPost:
        data = event.additional_data if isinstance(event.additional_data, dict) else {}

        title = _first_text(data, "nazov", "title", "name", "subject", "nadpis")
        text = event.text or _first_text(data, "popis", "text", "description") or ""

        url = _first_text(data, "url", "link", "href")
        news_id = data.get("newid") or data.get("newsid")
        if url is None and news_id is not None and edupage is not None:
            url = f"https://{edupage.subdomain}.edupage.org/news/?newid={news_id}"
        elif url is not None and url.startswith("/") and edupage is not None:
            url = f"https://{edupage.subdomain}.edupage.org{url}"

        kind = {
            EventType.NEWS: "news",
            EventType.ALBUM: "album",
            EventType.NOTICEBOARD: "noticeboard",
        }.get(event.event_type)

        return NoticeboardPost(
            post_id=event.event_id,
            title=title,
            text=text,
            author=event.author,
            published=event.timestamp,
            event_type=event.event_type,
            url=url,
            kind=kind,
            additional_data=data,
            event=event,
        )


class Noticeboard(Module):
    @ModuleHelper.logged_in
    def get_posts(
        self,
        date_from: date | None = None,
        types: Iterable[EventType] | None = None,
    ) -> list[NoticeboardPost]:
        """Get noticeboard entries, newest first.

        Args:
            date_from (Optional[datetime.date]): Read the history since this
                day. When omitted, only the notifications EduPage keeps loaded
                are read.
            types (Optional[Iterable[EventType]]): Timeline event types to
                include. Defaults to noticeboard entries, news and albums.

        Returns:
            list[NoticeboardPost]: Noticeboard posts, newest first.
        """

        timeline = TimelineEvents(self.edupage)

        if date_from is not None:
            events = timeline.get_notifications_history(date_from)
        else:
            events = timeline.get_notifications()

        wanted = set(types) if types is not None else set(DEFAULT_NOTICEBOARD_TYPES)

        posts = [
            NoticeboardPost.from_event(event, self.edupage)
            for event in events
            if event.event_type in wanted
        ]

        posts.sort(
            key=lambda post: post.published or datetime.min,
            reverse=True,
        )
        return posts

    @ModuleHelper.logged_in
    def get_news(self, date_from: date | None = None) -> list[NoticeboardPost]:
        """Get only the news posts from the noticeboard."""

        return self.get_posts(date_from, types=(EventType.NEWS,))

    @ModuleHelper.logged_in
    def get_photo_albums(self, date_from: date | None = None) -> list[NoticeboardPost]:
        """Get only the new-photo-album posts from the noticeboard.

        Use :class:`edupage_api.photos.Photos` to list and download the
        albums themselves.
        """

        return self.get_posts(date_from, types=(EventType.ALBUM,))