"""Lost and found (``straty a nálezy``).

EduPage publishes lost-and-found notices as ``lost`` timeline events. This
module turns those events into :class:`LostItem` objects and only reads data.

Nothing in this module changes data on EduPage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from edupage_api.homework import parse_datetime
from edupage_api.module import Module, ModuleHelper
from edupage_api.timeline import EventType, TimelineEvent, TimelineEvents

#: Timeline ``typ`` values that describe a lost-and-found notice.
LOST_TYPES: frozenset[str] = frozenset({"lost", "lostfound", "lost_found"})

_LOST_EVENT_TYPES: frozenset[EventType | None] = frozenset(
    {
        EventType.LOST_AND_FOUND,
    }
)

_FOUND_WORDS = ("najdene", "najdené", "found", "odovzdane", "odovzdané")


def _as_str(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_bool(value) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0

    text = str(value).strip().casefold()
    if text in {"1", "true", "yes", "y", "found", "najdene", "najdené"}:
        return True
    if text in {"0", "false", "no", "n", "lost", "stratené", "stratene"}:
        return False
    return None


@dataclass
class LostItem:
    """One lost-and-found notice."""

    item_id: int | None
    title: str | None
    description: str | None = None
    date: datetime | None = None
    location: str | None = None
    status: str | None = None
    found: bool | None = None
    contact: str | None = None
    category: str | None = None
    timestamp: datetime | None = None
    event_type: EventType | None = None
    raw_type: str | None = None
    author: object | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def is_found(self) -> bool:
        return self.found is True


class LostAndFound(Module):
    """Read lost-and-found notices from the timeline."""

    @staticmethod
    def _is_lost_item(event: TimelineEvent) -> bool:
        raw_type = (event.raw_type or "").strip().lower()
        return raw_type in LOST_TYPES or event.event_type in _LOST_EVENT_TYPES

    def _parse_event(self, event: TimelineEvent) -> LostItem | None:
        data = event.additional_data if isinstance(event.additional_data, dict) else {}

        title = (
            _as_str(data.get("nazov"))
            or _as_str(data.get("title"))
            or _as_str(data.get("name"))
            or _as_str(data.get("subject"))
            or _as_str(event.text)
        )
        description = (
            _as_str(data.get("popis"))
            or _as_str(data.get("details"))
            or _as_str(data.get("description"))
            or _as_str(data.get("poznamka"))
            or _as_str(data.get("note"))
        )

        status = _as_str(data.get("stav") or data.get("status"))
        found = _as_bool(
            data.get("najdene")
            if data.get("najdene") is not None
            else data.get("found")
            if data.get("found") is not None
            else data.get("is_found")
            if data.get("is_found") is not None
            else status
        )
        if found is None and status is not None:
            lowered = status.casefold()
            if any(word in lowered for word in _FOUND_WORDS):
                found = True
            elif "lost" in lowered or "strat" in lowered:
                found = False

        if title is None and description is None:
            return None

        return LostItem(
            item_id=event.event_id,
            title=title,
            description=description,
            date=(
                parse_datetime(data.get("datum"))
                or parse_datetime(data.get("date"))
                or parse_datetime(data.get("datetime"))
                or event.event_time
                or event.timestamp
            ),
            location=_as_str(
                data.get("miesto")
                or data.get("location")
                or data.get("miesto_najdenia")
                or data.get("room")
                or data.get("classroom")
            ),
            status=status,
            found=found,
            contact=_as_str(
                data.get("kontakt")
                or data.get("contact")
                or data.get("email")
                or data.get("phone")
            ),
            category=_as_str(
                data.get("kategoria") or data.get("category") or data.get("type")
            ),
            timestamp=event.timestamp,
            event_type=event.event_type,
            raw_type=event.raw_type,
            author=event.author,
            raw={"event": event, "data": data},
        )

    @ModuleHelper.logged_in
    def get_items(
        self, date_from: date | None = None, query: str | None = None
    ) -> list[LostItem]:
        """Get lost-and-found notices, newest first.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.
            query (Optional[str]): Case-insensitive text filter applied to the
                title, description and location.

        Returns:
            list[LostItem]: Lost-and-found notices.
        """

        if date_from is None:
            date_from = date.today() - timedelta(days=30)

        events = TimelineEvents(self.edupage).get_timeline_history(date_from)
        items = [
            item
            for item in (
                self._parse_event(event)
                for event in events
                if self._is_lost_item(event)
            )
            if item is not None
        ]

        if query:
            needle = query.strip().casefold()
            if needle:
                items = [
                    item
                    for item in items
                    if needle
                    in " ".join(
                        part
                        for part in (
                            item.title,
                            item.description,
                            item.location,
                            item.category,
                        )
                        if part
                    ).casefold()
                ]

        items.sort(
            key=lambda item: item.timestamp or item.date or datetime.min,
            reverse=True,
        )
        return items

    @ModuleHelper.logged_in
    def get_lost_and_found(
        self, date_from: date | None = None, query: str | None = None
    ) -> list[LostItem]:
        """Alias for :meth:`get_items`."""

        return self.get_items(date_from, query)

    @ModuleHelper.logged_in
    def search(
        self, query: str, date_from: date | None = None
    ) -> list[LostItem]:
        """Search lost-and-found notices by text."""

        return self.get_items(date_from, query)

    @ModuleHelper.logged_in
    def get_item(self, item: LostItem | int | str) -> LostItem | None:
        """Find one lost-and-found notice by object or timeline id."""

        if isinstance(item, LostItem):
            return item

        wanted = str(item)
        for candidate in self.get_items(date_from=date.today() - timedelta(days=365)):
            if str(candidate.item_id) == wanted:
                return candidate
        return None