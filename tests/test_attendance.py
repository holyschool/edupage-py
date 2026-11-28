import unittest
from datetime import date, datetime
from unittest.mock import patch

from edupage_api.attendance import (
    AbsenceStatus,
    Attendance,
    parse_attendance_payload,
)
from edupage_api.timeline import EventType, TimelineEvent


class FakeResponse:
    def __init__(self, text="", status_code=200, url=""):
        self.text = text
        self.status_code = status_code
        self.url = url


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(url)
        return self.responses.pop(0)


class FakeEdupage:
    def __init__(self, session, user_id="Student-832"):
        self.subdomain = "example"
        self.session = session
        self.is_logged_in = True
        self.data = {"userid": user_id}

    def get_user_id(self):
        return self.data.get("userid")


ATTENDANCE_HTML = (
    '<script>ASC.requireAsync("/dashboard/dochadzka.js#initZiak")'
    ".then((function(f){return f(gi123,gi456,"
    '{"dateStats":{"-832":{"2026-09-10":{"absent":3,"excused":2,"unexcused":1},'
    '"2026-09-11":{"absent":0,"excused":0,"unexcused":0}},'
    '"-999":{"2026-09-10":{"absent":1,"excused":1,"unexcused":0}}},'
    '"order":["-999","-832"]},[-999,-832],true);});</script>'
)


def timeline_event(event_id, raw_type, event_type, text, data=None):
    return TimelineEvent(
        event_id=event_id,
        timestamp=datetime(2026, 9, 10, 8),
        text=text,
        author="Teacher",
        recipient="Student",
        event_type=event_type,
        additional_data=data or {},
        raw_type=raw_type,
        event_time=datetime(2026, 9, 10),
    )


class AttendanceTests(unittest.TestCase):
    def test_parse_attendance_payload_stops_after_json_object(self):
        payload = parse_attendance_payload(ATTENDANCE_HTML)

        self.assertIn("dateStats", payload)
        self.assertEqual(payload["order"], ["-999", "-832"])
        self.assertEqual(payload["dateStats"]["-832"]["2026-09-10"]["absent"], 3)

    def test_invalid_page_raises_missing_data(self):
        from edupage_api.exceptions import MissingDataException

        with self.assertRaises(MissingDataException):
            parse_attendance_payload("<html>not attendance</html>")

    def test_get_absences_selects_logged_in_child(self):
        session = FakeSession(FakeResponse(text=ATTENDANCE_HTML))
        api = FakeEdupage(session)

        absences = Attendance(api).get_absences(date(2026, 9, 1))

        self.assertEqual(len(absences), 1)
        absence = absences[0]
        self.assertEqual(absence.date, datetime(2026, 9, 10))
        self.assertEqual(absence.status, AbsenceStatus.UNEXCUSED)
        self.assertEqual(absence.absent_lessons, 3)
        self.assertEqual(absence.excused_lessons, 2)
        self.assertEqual(absence.unexcused_lessons, 1)
        self.assertEqual(
            session.calls[0],
            "https://example.edupage.org/dashboard/eb.php?mode=attendance",
        )

    def test_get_absences_filters_old_days(self):
        session = FakeSession(FakeResponse(text=ATTENDANCE_HTML))
        api = FakeEdupage(session)

        self.assertEqual(
            Attendance(api).get_absences(date(2026, 9, 11)), []
        )

    def test_get_absence_notes_includes_reason_and_status(self):
        events = [
            timeline_event(
                1,
                "absence_note",
                EventType.ABSENCE_NOTE,
                "Please excuse my daughter.",
                {"title": "Doctor appointment"},
            ),
            timeline_event(
                2,
                "student_absent",
                EventType.STUDENT_ABSENT,
                "Absent from lesson 2.",
            ),
            timeline_event(
                3,
                "sprava",
                EventType.MESSAGE,
                "Not an absence",
            ),
        ]

        with patch(
            "edupage_api.attendance.TimelineEvents.get_timeline_history",
            return_value=events,
        ):
            notes = Attendance(FakeEdupage(None)).get_absence_notes(
                date(2026, 9, 1)
            )

        self.assertEqual(len(notes), 2)
        excused = next(note for note in notes if note.note_id == 1)
        self.assertEqual(excused.status, AbsenceStatus.EXCUSED)
        self.assertEqual(excused.reason, "Doctor appointment")
        self.assertEqual(excused.text, "Please excuse my daughter.")

        unexcused = next(note for note in notes if note.note_id == 2)
        self.assertEqual(unexcused.status, AbsenceStatus.UNEXCUSED)
        self.assertEqual(unexcused.reason, "Absent from lesson 2.")

    def test_absence_summary_totals_the_days(self):
        session = FakeSession(FakeResponse(text=ATTENDANCE_HTML))
        api = FakeEdupage(session)

        summary = Attendance(api).get_absence_summary(date(2026, 9, 1))

        self.assertEqual(
            summary,
            {
                "days": 1,
                "absent_lessons": 3,
                "excused_lessons": 2,
                "unexcused_lessons": 1,
            },
        )


if __name__ == "__main__":
    unittest.main()