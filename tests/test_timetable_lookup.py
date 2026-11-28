import unittest
from datetime import date
from unittest.mock import patch

from edupage_api import Edupage
from edupage_api.classes import Class
from edupage_api.classrooms import Classroom
from edupage_api.exceptions import (
    InvalidClassException,
    InvalidClassroomException,
    InvalidTeacherException,
    MissingDataException,
    RequestError,
)
from edupage_api.people import EduStudent, EduTeacher, Gender
from edupage_api.timetables import Timetable, Timetables


def teacher(person_id=25, name="Mgr. Anna Nováková"):
    return EduTeacher(person_id, name, Gender.FEMALE, None, "104", None)


def student(person_id=832, name="Jan Novák"):
    return EduStudent(person_id, name, Gender.MALE, None, -22, 5)


def classroom(classroom_id=7, name="Učebna fyziky", short="104"):
    return Classroom(classroom_id, name, short)


def edu_class(class_id=-22, name="IX. třída", short="IX"):
    return Class(class_id, name, short, None, None, 9)


class TimetableLookupTests(unittest.TestCase):
    def setUp(self):
        self.api = Edupage()
        self.api.is_logged_in = True
        self.api.subdomain = "example"
        self.day = date(2026, 9, 1)

    def test_teacher_is_resolved_from_a_name(self):
        with patch(
            "edupage_api.timetables.People.find_teacher", return_value=teacher()
        ) as find, patch(
            "edupage_api.timetables.Timetables.get_timetable",
            return_value=Timetable([]),
        ) as get:
            timetable = self.api.get_teacher_timetable("novakova", self.day)

        find.assert_called_once_with("novakova")
        get.assert_called_once_with(teacher(), self.day)
        self.assertEqual(timetable.lessons, [])

    def test_classroom_is_resolved_from_a_short_name(self):
        with patch(
            "edupage_api.timetables.Classrooms.find_classroom",
            return_value=classroom(),
        ) as find, patch(
            "edupage_api.timetables.Timetables.get_timetable", return_value=None
        ) as get:
            self.api.get_classroom_timetable("104", self.day)

        find.assert_called_once_with("104")
        get.assert_called_once_with(classroom(), self.day)

    def test_class_is_resolved_from_a_name(self):
        with patch(
            "edupage_api.timetables.Classes.find_class", return_value=edu_class()
        ) as find, patch(
            "edupage_api.timetables.Timetables.get_timetable",
            return_value=Timetable([]),
        ) as get:
            self.api.get_class_timetable("IX", self.day)

        find.assert_called_once_with("IX")
        get.assert_called_once_with(edu_class(), self.day)

    def test_student_is_resolved_from_a_name(self):
        with patch(
            "edupage_api.timetables.People.find_student", return_value=student()
        ) as find, patch(
            "edupage_api.timetables.Timetables.get_timetable",
            return_value=Timetable([]),
        ) as get:
            self.api.get_student_timetable("Jan", self.day)

        find.assert_called_once_with("Jan")
        get.assert_called_once_with(student(), self.day)

    def test_unknown_teacher_raises(self):
        with patch("edupage_api.timetables.People.find_teacher", return_value=None):
            with self.assertRaises(InvalidTeacherException):
                self.api.get_teacher_timetable("Nobody", self.day)

    def test_unknown_classroom_raises(self):
        with patch(
            "edupage_api.timetables.Classrooms.find_classroom", return_value=None
        ):
            with self.assertRaises(InvalidClassroomException):
                self.api.get_classroom_timetable("999", self.day)

    def test_unknown_class_raises(self):
        with patch("edupage_api.timetables.Classes.find_class", return_value=None):
            with self.assertRaises(InvalidClassException):
                self.api.get_class_timetable("XI", self.day)

    def test_unknown_student_raises(self):
        with patch("edupage_api.timetables.People.find_student", return_value=None):
            with self.assertRaises(MissingDataException):
                self.api.get_student_timetable("Nobody", self.day)


class TimetableErrorHandlingTests(unittest.TestCase):
    def setUp(self):
        self.api = Edupage()
        self.api.is_logged_in = True
        self.api.subdomain = "example"
        self.day = date(2026, 9, 1)

    def test_unrelated_request_errors_are_propagated(self):
        with patch.object(
            Timetables,
            "_Timetables__get_timetable_data",
            side_effect=RequestError("something else"),
        ):
            with self.assertRaises(RequestError):
                self.api.get_timetable(teacher(), self.day)

    def test_missing_permissions_are_translated(self):
        from edupage_api.exceptions import InsufficientPermissionsException

        with patch.object(
            Timetables,
            "_Timetables__get_timetable_data",
            side_effect=RequestError("insuficient permissions"),
        ):
            with self.assertRaises(InsufficientPermissionsException):
                self.api.get_timetable(teacher(), self.day)

    def test_empty_day_returns_none_instead_of_crashing(self):
        with patch.object(
            Timetables, "_Timetables__get_timetable_data", return_value=None
        ):
            self.assertIsNone(self.api.get_timetable(teacher(), self.day))


if __name__ == "__main__":
    unittest.main()