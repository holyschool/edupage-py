"""Read EduPage exams, tests and other assessment dates.

Exams are timeline events. This module reads the full timeline (not only the
messages tab) and turns the exam-like event types into :class:`Exam` objects.

Nothing in this module changes data on EduPage.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from edupage_api.homework import (
    _classroom_name,
    _subject_name,
    _teacher_name,
    parse_datetime,
)
from edupage_api.module import Module, ModuleHelper
from edupage_api.timeline import EventType, TimelineEvent, TimelineEvents

#: Timeline ``typ`` values that describe an exam/test date.
EXAM_TYPES: frozenset[str] = frozenset(
    {
        "exam",
        "bexam",
        "oexam",
        "rexam",
        "pexam",
        "sexam",
        "test",
        "etest",
        "etestprint",
        "testing",
        "testme",
        "testpridelenie",
    }
)

_EXAM_EVENT_TYPES: frozenset[EventType | None] = frozenset(
    {
        EventType.BIG_EXAM,
        EventType.ORAL_EXAM,
        EventType.PAPER,
        EventType.PROJECT_EXAM,
        EventType.SHORT_EXAM,
        EventType.TEST,
        EventType.ETEST,
        EventType.TESTING,
        EventType.TEST_ME_MODULE,
        EventType.EXAM_ASSIGNMENT,
    }
)


def _as_int(value) -> int | None:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_str(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


@dataclass
class Exam:
    """One exam or test date."""

    exam_id: int | None
    title: str
    date: datetime | None = None
    details: str | None = None
    subject_id: int | None = None
    subject_name: str | None = None
    teacher_id: int | None = None
    teacher_name: str | None = None
    classroom_id: int | None = None
    classroom_name: str | None = None
    type: str | None = None
    is_finished: bool = False
    is_done: bool = False
    done_at: datetime | None = None
    is_starred: bool = False
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def is_past(self) -> bool:
        return self.date is not None and self.date.date() < date.today()


class Exams(Module):
    """Read exam and test dates from the EduPage timeline."""

    @staticmethod
    def _is_exam(event: TimelineEvent) -> bool:
        raw_type = (event.raw_type or "").strip().lower()
        return raw_type in EXAM_TYPES or event.event_type in _EXAM_EVENT_TYPES

    def _parse_event(self, event: TimelineEvent) -> Exam | None:
        data = event.additional_data if isinstance(event.additional_data, dict) else {}

        title = (
            _as_str(data.get("nazov"))
            or _as_str(data.get("title"))
            or _as_str(event.text)
        )
        if not title:
            return None

        subject_id = _as_int(data.get("predmetid") or event.other_id)
        teacher_id = _as_int(data.get("ucitelid"))
        classroom_id = _as_int(data.get("classroomid") or data.get("miestnostid"))

        exam_date = (
            parse_datetime(data.get("date"))
            or parse_datetime(data.get("datetimefrom"))
            or event.event_time
            or event.timestamp
        )

        return Exam(
            exam_id=event.event_id,
            title=title,
            date=exam_date,
            details=_as_str(
                data.get("details")
                or data.get("popis")
                or data.get("description")
                or (event.text if event.text != title else None)
            ),
            subject_id=subject_id,
            subject_name=_subject_name(self.edupage, subject_id),
            teacher_id=teacher_id,
            teacher_name=_teacher_name(self.edupage, teacher_id),
            classroom_id=classroom_id,
            classroom_name=_classroom_name(self.edupage, classroom_id),
            type=_as_str(event.raw_type or data.get("typ")),
            is_finished=str(data.get("skoncil")) == "1",
            is_done=event.is_done,
            done_at=event.done_at,
            is_starred=event.is_starred,
            raw={"event": event, "data": data},
        )

    @ModuleHelper.logged_in
    def get_exams(
        self,
        date_from: date | None = None,
        date_to: date | None = None,
    ) -> list[Exam]:
        """Get all exam/test dates in a range.

        Args:
            date_from (Optional[datetime.date]): First day to read from the
                timeline. Defaults to 30 days ago.
            date_to (Optional[datetime.date]): Last day to include. When
                omitted, all later exams are returned.

        Returns:
            list[Exam]: Exams, soonest first.
        """

        if date_from is None:
            date_from = date.today() - timedelta(days=30)

        events = TimelineEvents(self.edupage).get_timeline_history(date_from)
        exams = [
            exam
            for exam in (
                self._parse_event(event)
                for event in events
                if self._is_exam(event)
            )
            if exam is not None
        ]

        if date_to is not None:
            exams = [
                exam
                for exam in exams
                if exam.date is None or exam.date.date() <= date_to
            ]

        exams.sort(
            key=lambda exam: (
                exam.date is None,
                exam.date or datetime.max,
                exam.exam_id or 0,
            )
        )
        return exams

    @ModuleHelper.logged_in
    def get_upcoming_exams(self, date_to: date | None = None) -> list[Exam]:
        """Get exams from today onwards."""

        today = date.today()
        return [
            exam
            for exam in self.get_exams(date_from=today, date_to=date_to)
            if exam.date is None or exam.date.date() >= today
        ]

    @ModuleHelper.logged_in
    def get_exam(self, exam: Exam | int | str) -> Exam | None:
        """Find one exam by object or timeline id."""

        if isinstance(exam, Exam):
            return exam

        wanted = str(exam)
        for candidate in self.get_exams(date_from=date.today() - timedelta(days=365)):
            if str(candidate.exam_id) == wanted:
                return candidate
        return None