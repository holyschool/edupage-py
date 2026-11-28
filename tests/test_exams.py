import json
import unittest
from datetime import date, datetime
from unittest.mock import patch

from edupage_api.exams import Exam, Exams
from edupage_api.timeline import EventType, TimelineEvent


class FakeEdupage:
    def __init__(self):
        self.subdomain = "example"
        self.is_logged_in = True
        self.data = {
            "dbi": {
                "subjects": {"12": {"name": "Mathematics", "short": "MAT"}},
                "teachers": {"7": {"firstname": "Jana", "lastname": "Nováková"}},
                "classrooms": {"3": {"name": "Room 104", "short": "104"}},
            }
        }

    def get_user_id(self):
        return "Student-832"


def event(
    event_id=1,
    raw_type="sexam",
    event_type=EventType.SHORT_EXAM,
    data=None,
    text="Short test",
):
    return TimelineEvent(
        event_id=event_id,
        timestamp=datetime(2026, 9, 1, 8),
        text=text,
        author="Teacher",
        recipient="Student",
        event_type=event_type,
        additional_data=data or {},
        raw_type=raw_type,
    )


class ExamTests(unittest.TestCase):
    def test_get_exams_parses_exam_data(self):
        events = [
            event(
                data={
                    "nazov": "Fractions test",
                    "date": "2026-09-25",
                    "details": "Chapters 1-3",
                    "predmetid": "12",
                    "ucitelid": "7",
                    "classroomid": "3",
                },
                text="Fractions test",
            ),
            event(
                event_id=2,
                raw_type="sprava",
                event_type=EventType.MESSAGE,
                text="Not an exam",
            ),
        ]

        with patch(
            "edupage_api.exams.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            exams = Exams(FakeEdupage()).get_exams(date(2026, 9, 1))

        self.assertEqual(len(exams), 1)
        exam = exams[0]
        self.assertEqual(exam.exam_id, 1)
        self.assertEqual(exam.title, "Fractions test")
        self.assertEqual(exam.date, datetime(2026, 9, 25))
        self.assertEqual(exam.subject_name, "Mathematics")
        self.assertEqual(exam.teacher_name, "Jana Nováková")
        self.assertEqual(exam.classroom_name, "Room 104")
        self.assertEqual(exam.type, "sexam")
        self.assertEqual(exam.details, "Chapters 1-3")

    def test_get_upcoming_exams_filters_past_dates(self):
        past = event(
            event_id=1,
            data={"nazov": "Old test", "date": "2020-01-01"},
        )
        future = event(
            event_id=2,
            data={"nazov": "New test", "date": "2099-01-01"},
        )

        with patch(
            "edupage_api.exams.TimelineEvents.get_timeline_history",
            return_value=[past, future],
        ):
            exams = Exams(FakeEdupage()).get_upcoming_exams()

        self.assertEqual([exam.exam_id for exam in exams], [2])

    def test_unknown_test_type_is_still_an_exam(self):
        unknown = event(
            event_id=5,
            raw_type="test",
            event_type=None,
            data={"nazov": "Quiz", "date": "2026-09-30"},
        )

        with patch(
            "edupage_api.exams.TimelineEvents.get_timeline_history",
            return_value=[unknown],
        ):
            exams = Exams(FakeEdupage()).get_exams(date(2026, 9, 1))

        self.assertEqual(len(exams), 1)
        self.assertEqual(exams[0].type, "test")

    def test_exam_object_is_returned_as_is(self):
        exam = Exam(exam_id=1, title="Test")
        self.assertIs(Exams(FakeEdupage()).get_exam(exam), exam)


if __name__ == "__main__":
    unittest.main()