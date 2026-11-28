import json
from dataclasses import dataclass
from datetime import date, datetime, time

from edupage_api.classes import Class, Classes
from edupage_api.classrooms import Classroom, Classrooms
from edupage_api.exceptions import (
    InsufficientPermissionsException,
    InvalidClassException,
    InvalidClassroomException,
    InvalidTeacherException,
    MissingDataException,
    RequestError,
    UnknownServerError,
)
from edupage_api.module import EdupageModule, Module, ModuleHelper
from edupage_api.people import EduStudent, EduTeacher, People
from edupage_api.subjects import Subject, Subjects
from edupage_api.utils import RequestUtil


@dataclass
class Lesson:
    period: int | None
    start_time: time
    end_time: time
    duration: int
    subject: Subject | None
    classes: list[Class] | None
    groups: list[str] | None
    teachers: list[EduTeacher] | None
    classrooms: list[Classroom] | None
    curriculum: str | None
    online_lesson_link: str | None
    is_cancelled: bool
    is_event: bool

    def is_online_lesson(self) -> bool:
        return self.online_lesson_link is not None

    @ModuleHelper.online_lesson
    def sign_into_lesson(self, edupage: EdupageModule):
        request_url = f"https://{edupage.subdomain}.edupage.org/dashboard/eb.php"

        response = edupage.session.get(request_url)

        gse_hash = response.content.decode().split("gsechash=")[1].split('"')[1]

        request_url = f"https://{edupage.subdomain}.edupage.org/dashboard/server/onlinelesson.js?__func=getOnlineLessonOpenUrl"
        today = datetime.today()
        post_data = {
            "__args": [
                None,
                {
                    "click": True,
                    "date": today.strftime("%Y-%m-%d"),
                    "ol_url": self.online_lesson_link,
                    "subjectid": self.subject_id,
                },
            ],
            "__gsh": gse_hash,
        }

        response = edupage.session.post(request_url, json=post_data)
        return json.loads(response.content.decode()).get("reload") is not None


@dataclass
class Timetable:
    lessons: list[Lesson]

    def __iter__(self):
        return iter(self.lessons)

    def get_lesson_at_time(self, time: time):
        for lesson in self.lessons:
            if time >= lesson.start_time and time <= lesson.end_time:
                return lesson

    def get_next_lesson_at_time(self, time: time):
        for lesson in self.lessons:
            if time < lesson.start_time:
                return lesson

    def get_next_online_lesson_at_time(self, time: time):
        for lesson in self.lessons:
            if time < lesson.start_time and lesson.is_online_lesson():
                return lesson

    def get_first_lesson(self):
        if len(self.lessons) > 0:
            return self.lessons[0]

    def get_last_lesson(self):
        if len(self.lessons) > 0:
            return self.lessons[-1]


class Timetables(Module):
    def get_school_year(self):
        dp = self.edupage.data.get("dp")

        if dp is None:
            raise MissingDataException("You have no dp! (try logging in again)")

        return dp.get("year")

    def __get_timetable_data(self, target_id: int, table: str, date: date):
        request_data = {
            "__args": [
                None,
                {
                    "year": self.get_school_year(),
                    "datefrom": date.strftime("%Y-%m-%d"),
                    "dateto": date.strftime("%Y-%m-%d"),
                    "table": table,
                    "id": str(target_id),
                    "showColors": True,
                    "showIgroupsInClasses": True,
                    "showOrig": True,
                    "log_module": "CurrentTTView",
                },
            ],
            "__gsh": self.edupage.gsec_hash,
        }

        request_url = (
            f"https://{self.edupage.subdomain}.edupage.org/"
            "timetable/server/currenttt.js?__func=curentttGetData"
        )

        timetable_data = self.edupage.session.post(
            request_url, json=request_data
        ).content.decode()
        timetable_data = json.loads(timetable_data)

        timetable_data_response = timetable_data.get("r")
        if timetable_data_response is None:
            raise MissingDataException("The server returned an incorrect response.")

        timetable_data_error = timetable_data_response.get("error")
        if timetable_data_error is not None:
            raise RequestError(
                f"Edupage returned an error response: {timetable_data_error}"
            )

        return timetable_data_response.get("ttitems")

    def __get_date_plan(self, date: date):
        csrf_request_url = (
            f"https://{self.edupage.subdomain}.edupage.org/dashboard/eb.php?mode=ttday"
        )
        csrf_response = self.edupage.session.get(csrf_request_url)

        gpid = csrf_response.text.split("gpid=")[1].split("&")[0]
        gsh = csrf_response.text.split("gsh=")[1].split('"')[0]

        next_gpid = int(gpid) + 1

        url = f"https://{self.edupage.subdomain}.edupage.org/gcall"
        curriculum_response = self.edupage.session.post(
            url,
            data=RequestUtil.encode_form_data(
                {
                    "gpid": str(next_gpid),
                    "gsh": gsh,
                    "action": "loadData",
                    "user": self.edupage.get_user_id(),
                    "changes": "{}",
                    "date": date.strftime("%Y-%m-%d"),
                    "dateto": date.strftime("%Y-%m-%d"),
                    "_LJSL": "4096",
                }
            ),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

        response_start = self.edupage.get_user_id() + '",'
        response_end = ",["

        if response_start not in curriculum_response.text:
            raise MissingDataException(
                "The server didn't return a timetable for this account."
            )

        curriculum_json = curriculum_response.text.split(response_start)[1].rsplit(
            response_end, 1
        )[0]

        data = json.loads(curriculum_json)

        dates = data.get("dates")
        date_plans = dates.get(date.strftime("%Y-%m-%d"))
        if date_plans is None:
            raise MissingDataException()

        return date_plans.get("plan")

    def __parse_timetable(self, plan):
        lessons = []
        for lesson in plan:
            if "header" in lesson and (
                not lesson.get("header")
                or lesson.get("header")[0].get("cmd") == "addlesson_t"
            ):
                continue

            period_str = lesson.get("uniperiod")
            period = int(period_str) if period_str.isdigit() else None

            start_time_str = lesson.get("starttime").replace("24:00", "23:59")
            start_time = (
                time(*map(int, start_time_str.split(":"))) if start_time_str else None
            )

            end_time_str = lesson.get("endtime").replace("24:00", "23:59")
            end_time = (
                time(*map(int, end_time_str.split(":"))) if end_time_str else None
            )

            duration = lesson.get("durationperiods", 1)
            try:
                duration = int(duration)
            except (TypeError, ValueError):
                duration = 1

            subject_id = lesson.get("subjectid")
            subject = Subjects(self.edupage).get_subject(subject_id)

            classes = [
                edu_class
                for class_id in lesson.get("classids", [])
                if (edu_class := Classes(self.edupage).get_class(class_id)) is not None
            ]

            groups = [group for group in lesson.get("groupnames") if group != ""]

            teachers = [
                teacher
                for teacher_id in lesson.get("teacherids", [])
                if (teacher := People(self.edupage).get_teacher(teacher_id)) is not None
            ]

            classrooms = [
                classroom
                for classroom_id in lesson.get("classroomids", [])
                if (classroom := Classrooms(self.edupage).get_classroom(classroom_id))
                is not None
            ]

            is_cancelled = (
                lesson.get("removed")
                or lesson.get("type") == "absent"
                or lesson.get("type") == ""
            )
            is_event = (
                lesson.get("type") == "event"
                or lesson.get("type") == "out"
                or lesson.get("main")
            ) or False

            online_lesson_link = lesson.get("ol_url")

            try:
                curriculum = lesson.get("flags", {}).get("dp0", {}).get(
                    "note_wd"
                ) or lesson.get("flags", {}).get("event", {}).get("name")
            except AttributeError:
                curriculum = None

            # Some school events carry their title outside flags.event.
            if not curriculum and is_event and subject is None:
                event_name = lesson.get("name")
                if isinstance(event_name, str) and event_name.strip():
                    curriculum = event_name

            lesson_object = Lesson(
                period,
                start_time,
                end_time,
                duration,
                subject,
                classes or None,
                groups or None,
                teachers or None,
                classrooms or None,
                curriculum or None,
                online_lesson_link,
                is_cancelled,
                is_event,
            )
            lessons.append(lesson_object)

        return Timetable(lessons)

    @ModuleHelper.logged_in
    def get_my_timetable(self, date: date) -> Timetable | None:
        selected_child_id = self.edupage._selected_child_id

        if selected_child_id is None and "Rodic" in self.edupage.get_user_id():
            raise MissingDataException(
                "A parent account has no timetable of its own, "
                "select a child with switch_to_child() first."
            )

        if selected_child_id is not None:
            student = People(self.edupage).get_student(selected_child_id)

            if student is None:
                raise MissingDataException(
                    f"Selected child with ID {selected_child_id} was not found."
                )

            return self.get_timetable(student, date)

        plan = self.__get_date_plan(date)
        return self.__parse_timetable(plan)

    @ModuleHelper.logged_in
    def get_timetable(
        self,
        target: EduTeacher | EduStudent | Class | Classroom,
        date: date,
    ) -> Timetable | None:

        lookup = {
            EduTeacher: ("teachers", "person_id"),
            EduStudent: ("students", "person_id"),
            Class: ("classes", "class_id"),
            Classroom: ("classrooms", "classroom_id"),
        }

        target_type = type(target)
        if target_type not in lookup:
            raise MissingDataException(
                "Timetables are available for teachers, students, classes "
                "and classrooms only."
            )

        table, target_id_attr = lookup[target_type]
        target_id = getattr(target, target_id_attr)

        try:
            timetable_data = self.__get_timetable_data(target_id, table, date)
        except RequestError as error:
            if "insuficient" in str(error).lower() or "insufficient" in str(
                error
            ).lower():
                raise InsufficientPermissionsException(
                    f"Missing permissions: {error}"
                ) from error
            raise
        except MissingDataException:
            raise
        except Exception as error:
            raise UnknownServerError(
                f"There was an unknown error: {error}"
            ) from error

        # EduPage answers with an empty list for a day without lessons.
        if timetable_data is None:
            return None

        return self.__parse_timetable(timetable_data)

    # Convenience lookups: accept the object, its id or its name.

    def __resolve_teacher(self, teacher: EduTeacher | int | str) -> EduTeacher:
        resolved = People(self.edupage).find_teacher(teacher)
        if resolved is None:
            raise InvalidTeacherException(f"Teacher not found: {teacher!r}")
        return resolved

    def __resolve_student(self, student: EduStudent | int | str) -> EduStudent:
        resolved = People(self.edupage).find_student(student)
        if resolved is None:
            raise MissingDataException(f"Student not found: {student!r}")
        return resolved

    def __resolve_class(self, edu_class: Class | int | str) -> Class:
        resolved = Classes(self.edupage).find_class(edu_class)
        if resolved is None:
            raise InvalidClassException(f"Class not found: {edu_class!r}")
        return resolved

    def __resolve_classroom(self, classroom: Classroom | int | str) -> Classroom:
        resolved = Classrooms(self.edupage).find_classroom(classroom)
        if resolved is None:
            raise InvalidClassroomException(f"Classroom not found: {classroom!r}")
        return resolved

    @ModuleHelper.logged_in
    def get_teacher_timetable(
        self, teacher: EduTeacher | int | str, date: date
    ) -> Timetable | None:
        """Get the timetable of a teacher.

        Args:
            teacher (Union[EduTeacher, int, str]): An `EduTeacher`, a teacher
                id, or a full/partial name (accents and case are ignored).
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The teacher's timetable for `date`.
        """

        return self.get_timetable(self.__resolve_teacher(teacher), date)

    @ModuleHelper.logged_in
    def get_classroom_timetable(
        self, classroom: Classroom | int | str, date: date
    ) -> Timetable | None:
        """Get the timetable of a classroom/room.

        Args:
            classroom (Union[Classroom, int, str]): A `Classroom`, a classroom
                id, its short number (``"104"``) or its full name.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The room's timetable for `date`.
        """

        return self.get_timetable(self.__resolve_classroom(classroom), date)

    @ModuleHelper.logged_in
    def get_class_timetable(
        self, edu_class: Class | int | str, date: date
    ) -> Timetable | None:
        """Get the timetable of a whole class.

        Args:
            edu_class (Union[Class, int, str]): A `Class`, a class id, its
                full name or its short name.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The class's timetable for `date`.
        """

        return self.get_timetable(self.__resolve_class(edu_class), date)

    @ModuleHelper.logged_in
    def get_student_timetable(
        self, student: EduStudent | int | str, date: date
    ) -> Timetable | None:
        """Get the timetable of a student of your class.

        Args:
            student (Union[EduStudent, int, str]): An `EduStudent`, a student
                id, or a full/partial name.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The student's timetable for `date`.
        """

        return self.get_timetable(self.__resolve_student(student), date)
