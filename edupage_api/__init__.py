import functools
from datetime import date, datetime
from io import TextIOWrapper
from typing import Optional, Union

import requests
from requests import Response

from edupage_api.classes import Class, Classes
from edupage_api.classrooms import Classroom, Classrooms
from edupage_api.chats import (
    Chat,
    ChatAttachment,
    ChatMessage,
    ChatParticipant,
    ChatSendResult,
    Chats,
    ChatWindow,
)
from edupage_api.attendance import (
    Absence,
    AbsenceNote,
    AbsenceStatus,
    Attendance,
)
from edupage_api.cloud import Cloud, EduCloudFile
from edupage_api.custom_request import CustomRequest
from edupage_api.exams import Exam, Exams
from edupage_api.grades import EduGrade, EduTextGrade, Grades, Term
from edupage_api.homework import Homework, HomeworkAttachment, Homeworks
from edupage_api.login import Login
from edupage_api.login_session import LoginSession
from edupage_api.lostfound import LostAndFound, LostItem
from edupage_api.twofactor import TwoFactorLogin
from edupage_api.lunches import Lunches, Meals
from edupage_api.messages import Messages
from edupage_api.module import EdupageModule
from edupage_api.noticeboard import Noticeboard, NoticeboardPost
from edupage_api.news import News, NewsArticle, NewsItem
from edupage_api.parent import Parent
from edupage_api.payments import Payment, Payments
from edupage_api.people import (
    EduAccount,
    EduStudent,
    EduStudentSkeleton,
    EduTeacher,
    People,
)
from edupage_api.plans import (
    CoursePlan,
    CurriculumPlan,
    PlanChapter,
    PlanMaterial,
    PlanMaterialFile,
    PlanMaterialType,
    PlanTopic,
    Plans,
)
from edupage_api.photos import Photo, PhotoAlbum, Photos
from edupage_api.ringing import RingingTime, RingingTimes
from edupage_api.subjects import Subject, Subjects
from edupage_api.substitution import Substitution, TimetableChange
from edupage_api.timeline import TimelineEvent, TimelineEvents
from edupage_api.timetables import Timetable, Timetables


class Edupage(EdupageModule):
    def __init__(self, request_timeout=5):
        """Initialize `Edupage` object.

        Args:
            request_timeout (int, optional): Length of request timeout in seconds.
                If want to upload bigger files, you will have to increase its value.
                Defaults to `5`.
        """

        self.data = None
        self.is_logged_in = False
        self.subdomain = None
        self.gsec_hash = None
        self.username = None
        self._selected_child_id = None

        self.session = requests.session()
        self.session.request = functools.partial(
            self.session.request, timeout=request_timeout
        )

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.logout()

    def login(
        self, username: str, password: str, subdomain: str
    ) -> TwoFactorLogin | None:
        """Login while specifying the subdomain to log into.

        Args:
            username (str): Your username.
            password (str): Your password.
            subdomain (str): Subdomain of your school (https://{subdomain}.edupage.org).

        Returns:
            Optional[TwoFactorLogin]: Returns `None` if no second factor was needed to login,
            or the `TwoFactorLogin` object that is used to complete 2fa.
        """

        return Login(self).login(username, password, subdomain)

    def login_auto(self, username: str, password: str) -> TwoFactorLogin | None:
        """Login using https://portal.edupage.org. If this doesn't work, please use `Edupage.login`.

        Args:
            username (str): Your username.
            password (str): Your password.

        Returns:
            Optional[TwoFactorLogin]: Returns `None` if no second factor was needed to login,
            or the `TwoFactorLogin` object that is used to complete 2fa.
        """

        return Login(self).login(username, password)

    def logout(self):
        """Log out of EduPage, invalidating the session on the server.

        The `Edupage` object is reset to its logged-out state and can be used
        to log in again. Calling this while not logged in only clears local state.
        """

        LoginSession(self).logout()

    def get_students(self) -> list[EduStudent] | None:
        """Get list of all students in your class.

        Returns:
            Optional[list[EduStudent]]: List of `EduStudent`s.
        """

        return People(self).get_students()

    def get_all_students(self) -> list[EduStudentSkeleton] | None:
        """Get list of all students in your school.

        Returns:
            Optional[list[EduStudentSkeleton]]: List of `EduStudentSkeleton`s.
        """

        return People(self).get_all_students()

    def get_teachers(self) -> list[EduTeacher] | None:
        """Get list of all teachers in your school.

        Returns:
            Optional[list[EduTeacher]]: List of `EduTeacher`s.
        """

        return People(self).get_teachers()

    def find_teacher(self, teacher: EduTeacher | int | str) -> EduTeacher | None:
        """Find a teacher by object, teacher id or (partial) name.

        Matching ignores case, accents and extra whitespace.
        """

        return People(self).find_teacher(teacher)

    def get_classrooms(self) -> list[Classroom] | None:
        """Get list of all classrooms in your school.

        Returns:
            Optional[list[Classroom]]: List of `Classroom`s.
        """

        return Classrooms(self).get_classrooms()

    def find_classroom(self, classroom: Classroom | int | str) -> Classroom | None:
        """Find a classroom by object, id, short number or full name."""

        return Classrooms(self).find_classroom(classroom)

    def get_classes(self) -> list[Class] | None:
        """Get list of all classes in your school.

        Returns:
            Optional[list[Class]]: List of `Class`es.
        """

        return Classes(self).get_classes()

    def find_class(self, edu_class: Class | int | str) -> Class | None:
        """Find a class by object, id, full name or short name."""

        return Classes(self).find_class(edu_class)

    def get_subjects(self) -> list[Subject] | None:
        """Get list of all subjects in your school.

        Returns:
            Optional[list[Subject]]: List of `Subject`s.
        """

        return Subjects(self).get_subjects()

    def get_plans(self) -> list[CoursePlan] | None:
        """Get all subject plans (curricula) available to the logged-in user.

        Returns:
            Optional[list[CoursePlan]]: List of `CoursePlan`s, or `None` when
            EduPage returns no course list.
        """

        return Plans(self).get_plans()

    def get_plan(
        self, plan_id: int | str, include_materials: bool = False
    ) -> CurriculumPlan | None:
        """Get the topic tree of a subject plan, including taught flags.

        Args:
            plan_id (Union[int, str]): The `plan_id` of a `CoursePlan`.
            include_materials (bool, optional): Also fetch the materials attached
                to each topic and store them in `PlanTopic.materials`.
                Defaults to `False`.

        Returns:
            Optional[CurriculumPlan]: The plan's topics and chapters, or `None`
            when the plan could not be read.
        """

        return Plans(self).get_plan(plan_id, include_materials)

    def get_plan_materials(self, plan_id: int | str) -> list[PlanMaterial] | None:
        """Get tests, presentations and other materials attached to a plan.

        Args:
            plan_id (Union[int, str]): The `plan_id` of a `CoursePlan`.

        Returns:
            Optional[list[PlanMaterial]]: Materials linked to the plan's topics,
            or `None` when EduPage returns no material list.
        """

        return Plans(self).get_plan_materials(plan_id)

    def get_material(self, test_id: int | str) -> dict | None:
        """Get the raw data of a material (test or presentation).

        Args:
            test_id (Union[int, str]): The material's object id, usually
                `PlanMaterial.object_id`.

        Returns:
            Optional[dict]: The unparsed `materialData` returned by EduPage,
            including `cardsData` widget JSON, or `None` when it is unavailable.
        """

        return Plans(self).get_material(test_id)

    def get_material_files(
        self, test_id: int | str
    ) -> list[PlanMaterialFile] | None:
        """Get files (usually a presentation ``.pptx``) attached to a material.

        Args:
            test_id (Union[int, str]): The material's object id, usually
                `PlanMaterial.object_id`.

        Returns:
            Optional[list[PlanMaterialFile]]: Files embedded in the material's
            cards, or `None` when the material is unavailable.
        """

        return Plans(self).get_material_files(test_id)

    def download_material_file(self, src: str) -> bytes:
        """Download a material file returned by `get_material_files`.

        Args:
            src (str): The file's `src` path.

        Returns:
            bytes: The raw file contents.
        """

        return Plans(self).download_material_file(src)

    def send_message(
        self, recipients: list[EduAccount] | EduAccount, body: str
    ) -> int:
        """Send message.

        Args:
            recipients (Optional[list[EduAccount]]): Recipients of your message (list of `EduAccount`s).
            body (str): Body of your message.

        Returns:
            int: The timeline id of the new message.
        """

        return Messages(self).send_message(recipients, body)

    def get_chats(self) -> list[Chat]:
        """Get all direct messages and group conversations (EduPage Chat).

        Returns:
            list[Chat]: Conversations with their names, participants, last
            message and (for subject groups) profile picture URL.
        """

        return Chats(self).get_chats()

    def get_chat(self, chat_id: int | str) -> ChatWindow:
        """Get one direct message or group conversation with its messages.

        Args:
            chat_id (Union[int, str]): A ``chatid`` from :meth:`get_chats`.

        Returns:
            ChatWindow: The conversation, participants and messages.
        """

        return Chats(self).get_chat(chat_id)

    def get_chat_messages(self, chat_id: int | str) -> list[ChatMessage]:
        """Get the messages of one direct message or group conversation."""

        return Chats(self).get_messages(chat_id)

    def send_chat_message(
        self,
        chat_id: Chat | ChatWindow | int | str,
        text: str = "",
        attachments: list | None = None,
    ) -> ChatSendResult:
        """Send a message to a direct message or group conversation.

        Args:
            chat_id (Union[Chat, ChatWindow, int, str]): A ``chatid`` (or a
                conversation object) from :meth:`get_chats`.
            text (str): Message text. May be empty when attaching files.
            attachments (Optional[list]): Paths, open binary files or
                :class:`ChatAttachment` objects. Paths and file objects are
                uploaded automatically.

        Returns:
            ChatSendResult: The server's data-sync response.
        """

        return Chats(self).send_message(chat_id, text, attachments)

    def send_chat_attachment(
        self,
        chat_id: Chat | ChatWindow | int | str,
        file,
        text: str = "",
    ) -> ChatSendResult:
        """Upload and send one attachment to a chat (optionally with a caption)."""

        return Chats(self).send_attachment(chat_id, file, text)

    def send_direct_message(
        self,
        recipient,
        text: str = "",
        attachments: list | None = None,
    ) -> ChatSendResult:
        """Send a direct message, reusing or creating the conversation.

        Args:
            recipient: The other person as an :class:`EduAccount` or a raw
                token such as ``Student-12``.
            text (str): Message text. May be empty when attaching files.
            attachments (Optional[list]): Files to attach.

        Returns:
            ChatSendResult: The server's data-sync response.
        """

        return Chats(self).send_direct_message(recipient, text, attachments)

    def send_group_message(
        self,
        participants: list,
        text: str = "",
        name: str | None = None,
        attachments: list | None = None,
    ) -> ChatSendResult:
        """Send a message to a group, reusing or creating the conversation.

        Args:
            participants (list): Group members as :class:`EduAccount` objects
                or chat tokens, or a single group token such as ``Plan2379``.
            text (str): Message text. May be empty when attaching files.
            name (Optional[str]): Name for a newly created group.
            attachments (Optional[list]): Files to attach.

        Returns:
            ChatSendResult: The server's data-sync response.
        """

        return Chats(self).send_group_message(
            participants, text, name, attachments
        )

    def upload_chat_attachment(self, file) -> ChatAttachment:
        """Upload a file so it can be attached to a chat message."""

        return Chats(self).upload_attachment(file)

    def download_chat_attachment(self, attachment: ChatAttachment | str) -> bytes:
        """Download the bytes of a chat attachment."""

        return Chats(self).download_attachment(attachment)

    def get_chat_group_picture(self, chat: Chat | ChatWindow | int | str) -> str | None:
        """Get the profile picture URL of a subject group conversation.

        Only subject groups (``Plan<id>``) have a profile picture. Returns
        ``None`` for direct messages and groups without one.
        """

        return Chats(self).get_group_picture(chat)

    def download_chat_group_picture(
        self, chat: Chat | ChatWindow | int | str
    ) -> bytes | None:
        """Download the profile picture of a subject group conversation."""

        return Chats(self).download_group_picture(chat)

    def create_chat(
        self, participants: list, name: str | None = None
    ) -> Chat:
        """Find or create a direct message or group conversation.

        Args:
            participants (list): :class:`EduAccount` objects or raw chat tokens
                (``Student-1``, ``Ucitel-2``, ``Plan-3``, ``Trieda-4``, ...).
            name (Optional[str]): Name for a new group conversation.

        Returns:
            Chat: The existing or newly created conversation.
        """

        return Chats(self).create_chat(participants, name)

    def get_my_timetable(self, date: date) -> Timetable | None:
        """Get timetable for the logged-in user on a specified date.

        Args:
            date (datetime.date): The date for which you want to get timetable

        Returns:
            Optional[Timetable]: `Timetable` object for the specified date, if available; otherwise, `None`.
        """

        return Timetables(self).get_my_timetable(date)

    def get_meals(self, date: date) -> Meals | None:
        """Get lunches.

        Args:
            date (datetime.date): Date from which you want to get lunches.

        Returns:
            Optional[Lunch]: Lunch object for entered date.
        """

        return Lunches(self).get_meals(date)

    def get_notifications(self) -> list[TimelineEvent]:
        """Get list of all available notifications.

        Returns:
            list[TimelineEvent]: List of `TimelineEvent`s.
        """

        return TimelineEvents(self).get_notifications()

    def get_notification_history(self, date_from: date) -> list[TimelineEvent]:
        """Get a list of all available notifications since `date_from` (until now).

        This method can be used instead of `get_notifications` if notifications older than
        1 month are needed.

        Args:
            date_from (datetime.date): The first day of the date range

        Returns:
            list[TimelineEvent]: List of all notifications since `date_from` up to now.
        """
        return TimelineEvents(self).get_notifications_history(date_from)

    def get_homeworks(self, date_from: date | None = None) -> list[Homework]:
        """Get homework assigned or due since ``date_from``.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.

        Returns:
            list[Homework]: Homework items, soonest due first.
        """

        return Homeworks(self).get_homeworks(date_from)

    def get_homework(
        self, homework: Homework | int | str, date_from: date | None = None
    ) -> Homework | None:
        """Find one homework by object, ``homeworkid`` or timeline id."""

        return Homeworks(self).get_homework(homework, date_from)

    def get_homework_attachments(
        self, homework: Homework | int | str, date_from: date | None = None
    ) -> list[HomeworkAttachment]:
        """Get all files attached to homework, including linked e-test files."""

        return Homeworks(self).get_attachments(homework, date_from)

    def download_homework_attachment(
        self, attachment: HomeworkAttachment | str
    ) -> bytes:
        """Download one homework attachment."""

        return Homeworks(self).download_attachment(attachment)

    def set_homework_done(
        self, homework: Homework | int | str, done: bool = True
    ) -> bool:
        """Mark homework as done (or not done)."""

        return Homeworks(self).set_done(homework, done)

    def set_homework_important(
        self, homework: Homework | int | str, important: bool = True
    ) -> bool:
        """Star (or unstar) homework."""

        return Homeworks(self).set_important(homework, important)

    def get_exams(
        self, date_from: date | None = None, date_to: date | None = None
    ) -> list[Exam]:
        """Get exam and test dates from the timeline.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.
            date_to (Optional[datetime.date]): Last day to include.

        Returns:
            list[Exam]: Exams, soonest first.
        """

        return Exams(self).get_exams(date_from, date_to)

    def get_upcoming_exams(self, date_to: date | None = None) -> list[Exam]:
        """Get exams from today onwards."""

        return Exams(self).get_upcoming_exams(date_to)

    def get_exam(self, exam: Exam | int | str) -> Exam | None:
        """Find one exam by object or timeline id."""

        return Exams(self).get_exam(exam)

    def get_absences(self, date_from: date | None = None) -> list[Absence]:
        """Get per-day absence counts.

        Args:
            date_from (Optional[datetime.date]): Ignore days before this date.
                Defaults to 30 days ago.

        Returns:
            list[Absence]: Days with at least one absent lesson, newest first.
        """

        return Attendance(self).get_absences(date_from)

    def get_absence_notes(
        self, date_from: date | None = None
    ) -> list[AbsenceNote]:
        """Get the read-only absence notes/excuses from the timeline.

        Each note contains the written message/reason for the absence.
        """

        return Attendance(self).get_absence_notes(date_from)

    def get_absence_summary(self, date_from: date | None = None) -> dict:
        """Get lesson/day totals for the absences in the given period."""

        return Attendance(self).get_absence_summary(date_from)

    def get_payments(self, date_from: date | None = None) -> list[Payment]:
        """Get payment and finance notifications from the timeline.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.

        Returns:
            list[Payment]: Payment notifications, newest first.
        """

        return Payments(self).get_payments(date_from)

    def get_finances(self, date_from: date | None = None) -> list[Payment]:
        """Alias for :meth:`get_payments`."""

        return Payments(self).get_finances(date_from)

    def get_unpaid_payments(self, date_from: date | None = None) -> list[Payment]:
        """Get payments that EduPage reports as not paid."""

        return Payments(self).get_unpaid(date_from)

    def get_payment(self, payment: Payment | int | str) -> Payment | None:
        """Find one payment by object or timeline id."""

        return Payments(self).get_payment(payment)

    def get_lost_and_found(
        self, date_from: date | None = None, query: str | None = None
    ) -> list[LostItem]:
        """Get lost-and-found notices from the timeline.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.
            query (Optional[str]): Case-insensitive text filter.

        Returns:
            list[LostItem]: Lost-and-found notices, newest first.
        """

        return LostAndFound(self).get_items(date_from, query)

    def search_lost_and_found(
        self, query: str, date_from: date | None = None
    ) -> list[LostItem]:
        """Search lost-and-found notices by text."""

        return LostAndFound(self).search(query, date_from)

    def get_lost_item(self, item: LostItem | int | str) -> LostItem | None:
        """Find one lost-and-found notice by object or timeline id."""

        return LostAndFound(self).get_item(item)

    def get_news(self, limit: int | None = None) -> list[NewsItem]:
        """Get the school's news feed (from the public ``/rss/news`` endpoint).

        Args:
            limit (Optional[int]): Return at most this many items, newest first.

        Returns:
            list[NewsItem]: The published news items.
        """

        return News(self).get_news(limit)

    def get_news_item(self, news_id: int | str) -> NewsArticle:
        """Get a single news item including its full text.

        Args:
            news_id (Union[int, str]): The `NewsItem.news_id` of the article.

        Returns:
            NewsArticle: The article body and metadata.
        """

        return News(self).get_news_item(news_id)

    def get_noticeboard(
        self, date_from: date | None = None
    ) -> list[NoticeboardPost]:
        """Get noticeboard entries (noticeboard, news and new albums).

        Args:
            date_from (Optional[datetime.date]): Read the history since this
                day instead of only the currently loaded notifications.

        Returns:
            list[NoticeboardPost]: Posts, newest first.
        """

        return Noticeboard(self).get_posts(date_from)

    def get_photo_albums(self) -> list[PhotoAlbum]:
        """Get the photo albums of the school gallery (``/photos/``).

        Returns:
            list[PhotoAlbum]: The albums visible to the logged-in account.
        """

        return Photos(self).get_albums()

    def get_photo_album_photos(self, album: PhotoAlbum | str) -> PhotoAlbum:
        """Get an album with the photos visible in its markup.

        Args:
            album (Union[PhotoAlbum, str]): An album from `get_photo_albums`,
                an album URL, or a URL hash such as
                ``#photos:text/text37:140``.

        Returns:
            PhotoAlbum: The album with its `photos` filled in where available.
        """

        return Photos(self).get_album_photos(album)

    def download_photo(self, photo: Photo | str) -> bytes:
        """Download one gallery photo and return its raw bytes."""

        return Photos(self).download_photo(photo)

    def download_photo_album(
        self, album: PhotoAlbum, directory: str
    ) -> list:
        """Download every photo of an album into ``directory``.

        Returns:
            list[pathlib.Path]: The written files.
        """

        return Photos(self).download_album(album, directory)

    def cloud_upload(self, fd: TextIOWrapper) -> EduCloudFile:
        """Upload file to EduPage cloud.

        Args:
            fd (TextIOWrapper): File you want to upload.

        Returns:
            EduCloudFile: Object of uploaded file.
        """

        return Cloud(self).upload_file(fd)

    def cloud_list(self) -> list[EduCloudFile]:
        """List the files stored in the logged-in user's EduPage cloud.

        Returns:
            list[EduCloudFile]: The cloud files.
        """

        return Cloud(self).list_files()

    def cloud_download(self, file: EduCloudFile | str) -> bytes:
        """Download a cloud file and return its raw bytes.

        Args:
            file (Union[EduCloudFile, str]): File object or its path.

        Returns:
            bytes: The raw file contents.
        """

        return Cloud(self).download_file(file)

    def cloud_download_to(
        self, file: EduCloudFile | str, destination: str
    ):
        """Download a cloud file into ``destination`` and return its path."""

        return Cloud(self).download_file_to(file, destination)

    def cloud_delete(self, file: EduCloudFile | int | str) -> bool:
        """Delete a file from the EduPage cloud.

        Args:
            file (Union[EduCloudFile, int, str]): File object or its cloud id.

        Returns:
            bool: Whether EduPage accepted the deletion.
        """

        return Cloud(self).delete_file(file)

    def get_grades(self) -> list[EduGrade]:
        """Get a list of all available grades.

        Returns:
            list[EduGrade]: List of `EduGrade`s.
        """

        return Grades(self).get_grades(year=None, term=None)

    def get_text_grades(self) -> list[EduTextGrade]:
        """Get a list of all text grades (commendations).

        Returns:
            list[EduTextGrade]: List of `EduTextGrade`s
        """

        return Grades(self).get_text_grades(year=None, term=None)

    def get_grades_for_term(self, year: int, term: Term) -> list[EduGrade]:
        """Get a list of all available grades for a given year and term

        Returns:
            list[EduGrade]: List of `EduGrade`s
        """

        return Grades(self).get_grades(year=year, term=term)

    def get_text_grades_for_term(self, year: int, term: Term) -> list[EduTextGrade]:
        """Get a list of all available text grades (commendations) for a given year and term

        Returns:
            list[EduTextGrade]: List of `EduTextGrade`s
        """

        return Grades(self).get_text_grades(year=year, term=term)

    def get_user_id(self) -> str:
        """Get your EduPage user ID.

        Returns:
            str: Your EduPage user ID.
        """

        return self.data.get("userid")

    def custom_request(
        self, url: str, method: str, data: str = "", headers: dict = {}
    ) -> Response:
        """Send custom request to EduPage.

        Args:
            url (str): URL endpoint.
            method (str): Method (`GET` or `POST`).
            data (str, optional): Request data. Defaults to `""`.
            headers (dict, optional): Request headers. Defaults to `{}`.

        Returns:
            Response: Response.
        """

        return CustomRequest(self).custom_request(url, method, data, headers)

    def get_missing_teachers(self, date: date) -> list[EduTeacher]:
        """Get missing teachers for a given date.

        Args:
            date (datetime.date): The date you want to get this information for.

        Returns:
            list[EduTeacher]: List of the missing teachers for `date`.
        """
        return Substitution(self).get_missing_teachers(date)

    def get_timetable_changes(self, date: date) -> list[TimetableChange]:
        """Get the changes in the timetable for a given date.

        Args:
            date (datetime.date): The date you want to get this information for.

        Returns:
            list[TimetableChange]: List of changes in the timetable.
        """
        return Substitution(self).get_timetable_changes(date)

    def get_school_year(self) -> int:
        """Returns the current school year.

        Returns:
            int: The starting year of the current school year.
        """
        return Timetables(self).get_school_year()

    def get_timetable(
        self,
        target: EduTeacher | EduStudent | Class | Classroom,
        date: date,
    ) -> Timetable | None:
        """Get timetable of a teacher, student, class, or classroom for a specific date.

        Args:
            target (Union[EduTeacher, EduStudent, Class, Classroom]): The target entity whose timetable you want.
            date (datetime.date): The date for which you want the timetable.

        Returns:
            Optional[Timetable]: `Timetable` object for the specified date, if available; otherwise, `None`.
        """

        return Timetables(self).get_timetable(target, date)

    def get_teacher_timetable(
        self, teacher: EduTeacher | int | str, date: date
    ) -> Timetable | None:
        """Get a teacher's timetable by object, teacher id or name.

        Args:
            teacher (Union[EduTeacher, int, str]): Teacher to look up.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The teacher's timetable.
        """

        return Timetables(self).get_teacher_timetable(teacher, date)

    def get_classroom_timetable(
        self, classroom: Classroom | int | str, date: date
    ) -> Timetable | None:
        """Get a classroom's timetable by object, id, number or name.

        Args:
            classroom (Union[Classroom, int, str]): Room to look up.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The room's timetable.
        """

        return Timetables(self).get_classroom_timetable(classroom, date)

    def get_class_timetable(
        self, edu_class: Class | int | str, date: date
    ) -> Timetable | None:
        """Get a class's timetable by object, id, full name or short name.

        Args:
            edu_class (Union[Class, int, str]): Class to look up.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The class's timetable.
        """

        return Timetables(self).get_class_timetable(edu_class, date)

    def get_student_timetable(
        self, student: EduStudent | int | str, date: date
    ) -> Timetable | None:
        """Get a student's timetable by object, student id or name.

        Args:
            student (Union[EduStudent, int, str]): Student to look up.
            date (datetime.date): The requested day.

        Returns:
            Optional[Timetable]: The student's timetable.
        """

        return Timetables(self).get_student_timetable(student, date)

    def get_next_ringing_time(self, date_time: datetime) -> RingingTime:
        """Get the next lesson's ringing time for given `date_time`.

        Args:
            date_time (datetime.datetime): The (date)time you want to get this information for.

        Returns:
            RingingTime: The type (break or lesson) and time of the next ringing.
        """
        return RingingTimes(self).get_next_ringing_time(date_time)

    def switch_to_child(self, child: EduAccount | int):
        """Switch to an account of a child - can only be used on parent accounts

        Args:
            child (EduAccount | int): The account or `person_id` of the child you want to switch to

        Note: When you switch to a child account, all other methods will return data as if you were logged in as `child`
        """
        Parent(self).switch_to_child(child)

    def switch_to_parent(self):
        """Switches back to your parent account - can only be used on parent accounts"""
        Parent(self).switch_to_parent()

    def get_subdomains(self) -> list[str]:
        """Get the subdomains of the schools your parent account has access to - can only be used on parent accounts.

        Returns:
            list[str]: The subdomain of each school (including the one you're currently logged into).
        """
        return Parent(self).get_subdomains()

    @classmethod
    def from_session_id(cls, session_id: str, subdomain: str, username: str):
        """Create an `Edupage` instance with a session id and subdomain.

        Args:
            session_id (str): The `PHPSESSID` cookie.
            subdomain (str): Subdomain of the school which cookie is from.
            username (str): The username of the account this session_id is from.

        Returns:
            Edupage: A new `Edupage` instance.
        """
        instance = cls()

        LoginSession(instance).reload_data(subdomain, session_id, username)

        return instance
