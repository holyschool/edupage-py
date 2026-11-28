"""Attendance, absences and absence notes (``dochádzka``).

EduPage exposes two complementary views:

* ``/dashboard/eb.php?mode=attendance`` aggregates the real per-day lesson
  counts for the logged-in student (or the selected child of a parent account).
* The timeline carries the individual absence notifications, including the
  written excuse/reason (``ospravedlnenka``, ``absence_note``, ...).

:meth:`Attendance.get_absences` reads the aggregate counts, while
:meth:`Attendance.get_absence_notes` reads the read-only timeline notes.

Nothing in this module changes attendance data on EduPage.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum

from edupage_api.exceptions import (
    ExpiredSessionException,
    MissingDataException,
    RequestError,
)
from edupage_api.module import Module, ModuleHelper
from edupage_api.timeline import EventType, TimelineEvent, TimelineEvents

_ATTENDANCE_MARKER = 'ASC.requireAsync("/dashboard/dochadzka.js#initZiak").then'
_CALL_ARGUMENTS = re.compile(r"f\(\s*gi\d+\s*,\s*gi\d+\s*,")
_DATE_KEYS = ("dateStats", "order")

#: Raw timeline ``typ`` values that describe an absence or a late arrival.
ABSENCE_NOTE_TYPES: frozenset[str] = frozenset(
    {
        "ospravedlnenka",
        "ospravedlnenka_reminder",
        "student_absent",
        "absence_note",
        "zameskane",
    }
)

_ABSENCE_EVENT_TYPES: frozenset[EventType | None] = frozenset(
    {
        EventType.EXCUSED_LESSON,
        EventType.EXCUSED_LESSON_REMINDER,
        EventType.STUDENT_ABSENT,
        EventType.ABSENCE_NOTE,
        EventType.LATE,
    }
)


class AbsenceStatus(str, Enum):
    EXCUSED = "excused"
    UNEXCUSED = "unexcused"
    UNKNOWN = "unknown"


def _as_int(value) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _as_str(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _parse_day(value) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _as_str(value)
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None





@dataclass
class Absence:
    """One day of absence with the aggregated lesson counts."""

    timeline_id: int | None
    status: AbsenceStatus
    date: datetime | None
    lesson_info: str | None = None
    text: str | None = None
    excuse_reason: str | None = None
    absent_lessons: int = 0
    excused_lessons: int = 0
    unexcused_lessons: int = 0
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def day(self) -> date | None:
        return self.date.date() if self.date else None


@dataclass
class AbsenceNote:
    """A read-only absence note or excuse from the timeline."""

    note_id: int | None
    date: datetime | None
    text: str | None
    reason: str | None
    status: AbsenceStatus
    raw_type: str | None = None
    event_type: EventType | None = None
    author: object | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def is_excused(self) -> bool:
        return self.status == AbsenceStatus.EXCUSED


def parse_attendance_payload(html: str) -> dict:
    """Extract the JSON payload embedded in the attendance page.

    The page calls ``ASC.requireAsync("/dashboard/dochadzka.js#initZiak")`` and
    passes the attendance JSON as an argument. The payload is followed by the
    list of student ids, so a plain ``json.loads`` on the whole page cannot be
    used; the decoder is stopped after the first complete object instead.
    """

    if not html or _ATTENDANCE_MARKER not in html:
        raise MissingDataException("Unexpected attendance response")

    tail = html.split(_ATTENDANCE_MARKER, 1)[1]

    match = _CALL_ARGUMENTS.search(tail)
    if match:
        tail = tail[match.end() :]
    else:
        # Fall back to the brace right before the payload's first known key.
        positions = [
            tail.find(f'"{key}"') for key in _DATE_KEYS if tail.find(f'"{key}"') >= 0
        ]
        if positions:
            brace = tail.rfind("{", 0, min(positions))
            if brace >= 0:
                tail = tail[brace:]
        else:
            brace = tail.find("{")
            if brace >= 0:
                tail = tail[brace:]

    tail = tail.lstrip()
    try:
        payload, _ = json.JSONDecoder().raw_decode(tail)
    except (ValueError, json.JSONDecodeError) as error:
        raise MissingDataException("Unexpected attendance response") from error

    if isinstance(payload, list):
        payload = next((item for item in payload if isinstance(item, dict)), None)

    if not isinstance(payload, dict):
        raise MissingDataException("Unexpected attendance response")
    return payload


class Attendance(Module):
    """Read attendance summaries and absence notes."""

    def _host(self) -> str:
        return f"https://{self.edupage.subdomain}.edupage.org"

    def _get_html(self) -> str:
        response = self.edupage.session.get(
            f"{self._host()}/dashboard/eb.php?mode=attendance"
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in getattr(response, "url", ""):
            raise ExpiredSessionException(
                "EduPage redirected the attendance request to the login page."
            )

        return response.text

    @staticmethod
    def _select_student_key(payload: dict, date_stats: dict) -> str | None:
        order = payload.get("order")
        available = [
            str(item)
            for item in (order if isinstance(order, list) else [])
            if str(item) in date_stats
        ]
        if not available:
            return next(iter(date_stats), None)

        return available[0]

    def _self_key(self) -> str | None:
        try:
            user_id = self.edupage.get_user_id()
        except Exception:
            user_id = None

        if not user_id:
            return None

        digits = "".join(character for character in str(user_id) if character.isdigit() or character == "-")
        if not digits:
            return None
        return digits if digits.startswith("-") else f"-{digits}"

    def _select_own_student_key(self, payload: dict, date_stats: dict) -> str | None:
        self_key = self._self_key()
        if self_key is not None and self_key in date_stats:
            return self_key
        return self._select_student_key(payload, date_stats)

    @ModuleHelper.logged_in
    def get_absences(self, date_from: date | None = None) -> list[Absence]:
        """Get per-day absence counts.

        Args:
            date_from (Optional[datetime.date]): Ignore days before this date.
                Defaults to 30 days ago.

        Returns:
            list[Absence]: Days with at least one absent lesson, newest first.
        """

        if date_from is None:
            date_from = date.today() - timedelta(days=30)

        payload = parse_attendance_payload(self._get_html())
        date_stats = payload.get("dateStats")
        if not isinstance(date_stats, dict):
            return []

        student_key = self._select_own_student_key(payload, date_stats)
        if student_key is None:
            return []

        days = date_stats.get(student_key)
        if not isinstance(days, dict):
            return []

        absences: list[Absence] = []
        for day_key, stats in days.items():
            if not isinstance(stats, dict):
                continue

            absent = _as_int(stats.get("absent"))
            if absent <= 0:
                continue

            day = _parse_day(day_key)
            if day is None or day < date_from:
                continue

            unexcused = _as_int(stats.get("unexcused"))
            excused = _as_int(stats.get("excused"))
            if unexcused > 0:
                status = AbsenceStatus.UNEXCUSED
            elif excused > 0:
                status = AbsenceStatus.EXCUSED
            else:
                status = AbsenceStatus.UNKNOWN

            lesson_info = _as_str(
                stats.get("lessonInfo")
                or stats.get("lessons")
                or stats.get("info")
            )

            absences.append(
                Absence(
                    timeline_id=day.toordinal(),
                    status=status,
                    date=datetime(day.year, day.month, day.day),
                    lesson_info=lesson_info,
                    text=_as_str(stats.get("text")),
                    excuse_reason=_as_str(
                        stats.get("reason") or stats.get("excuse")
                    ),
                    absent_lessons=absent,
                    excused_lessons=excused,
                    unexcused_lessons=unexcused,
                    raw=stats,
                )
            )

        absences.sort(key=lambda absence: absence.date or datetime.min, reverse=True)
        return absences

    @ModuleHelper.logged_in
    def get_absence_notes(self, date_from: date | None = None) -> list[AbsenceNote]:
        """Get the read-only absence notes/excuses from the timeline.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.

        Returns:
            list[AbsenceNote]: Notes with their message/reason, newest first.
        """

        if date_from is None:
            date_from = date.today() - timedelta(days=30)

        events = TimelineEvents(self.edupage).get_timeline_history(date_from)
        notes = [
            self._parse_note(event)
            for event in events
            if self._is_absence_note(event)
        ]
        notes = [note for note in notes if note is not None]
        notes.sort(key=lambda note: note.date or datetime.min, reverse=True)
        return notes

    @staticmethod
    def _is_absence_note(event: TimelineEvent) -> bool:
        raw_type = (event.raw_type or "").strip().lower()
        return raw_type in ABSENCE_NOTE_TYPES or event.event_type in _ABSENCE_EVENT_TYPES

    @staticmethod
    def _parse_note(event: TimelineEvent) -> AbsenceNote | None:
        data = event.additional_data if isinstance(event.additional_data, dict) else {}
        raw_type = (event.raw_type or "").strip().lower()

        status = (
            AbsenceStatus.EXCUSED
            if raw_type.startswith("ospravedlnenka") or raw_type == "absence_note"
            else AbsenceStatus.UNEXCUSED
        )

        reason = _as_str(
            data.get("title")
            or data.get("nazov")
            or data.get("reason")
            or data.get("dovod")
            or data.get("excuse")
            or data.get("ospravedlnenie")
        )
        text = _as_str(data.get("messageContent") or event.text)

        if reason is None and text is not None:
            reason = text

        if text is None and reason is not None:
            text = reason

        if text is None and reason is None:
            return None

        return AbsenceNote(
            note_id=event.event_id,
            date=event.event_time or event.timestamp,
            text=text,
            reason=reason,
            status=status,
            raw_type=event.raw_type,
            event_type=event.event_type,
            author=event.author,
            raw={"event": event, "data": data},
        )

    @ModuleHelper.logged_in
    def get_absence_summary(self, date_from: date | None = None) -> dict:
        """Get totals for the absences returned by :meth:`get_absences`."""

        absences = self.get_absences(date_from)
        return {
            "days": len(absences),
            "absent_lessons": sum(item.absent_lessons for item in absences),
            "excused_lessons": sum(item.excused_lessons for item in absences),
            "unexcused_lessons": sum(item.unexcused_lessons for item in absences),
        }