"""Read and track EduPage homework (``domáce úlohy``).

EduPage serves homework through the timeline:

* ``POST /timeline/?module=todo&akcia=getData&filterTab=homework`` returns the
  homework items for a date range.
* ``POST /timeline/?akcia=homeworkFlag`` marks an item as done or starred.

Some homework also links an e-test. The files of such a test live in the
e-learning material, not on the timeline item, so :meth:`Homeworks.get_attachments`
also reads ``/elearning/?cmd=EtestCreator&akcia=getResultsData`` when the item has
a ``superid``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from edupage_api.compression import RequestData
from edupage_api.exceptions import RequestError
from edupage_api.module import Module, ModuleHelper

_DATETIME_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
_DATE_FORMAT = "%Y-%m-%d"


def _json_dict(value) -> dict:
    if isinstance(value, dict):
        return value
    if not isinstance(value, str) or not value.strip():
        return {}

    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def parse_datetime(value) -> datetime | None:
    """Parse an EduPage date/datetime string (or datetime) into a datetime."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day)

    text = str(value).strip()
    if not text:
        return None

    for fmt in _DATETIME_FORMATS:
        parsed = ModuleHelper.strptime_or_none(text[:19], fmt)
        if parsed is not None:
            return parsed

    parsed_date = ModuleHelper.strptime_or_none(text[:10], _DATE_FORMAT)
    if parsed_date is not None:
        return parsed_date
    return None


def parse_date(value) -> date | None:
    parsed = parse_datetime(value)
    return parsed.date() if parsed else None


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


def dbi_label(edupage, table: str, item_id, *fields: str) -> str | None:
    """Resolve an id through the school's ``dbi`` table."""

    item_id = _as_str(item_id)
    if item_id is None:
        return None

    data = getattr(edupage, "data", None) or {}
    dbi = data.get("dbi") if isinstance(data, dict) else None
    entries = dbi.get(table) if isinstance(dbi, dict) else None
    entry = entries.get(item_id) if isinstance(entries, dict) else None
    if not isinstance(entry, dict):
        return None

    for name in fields:
        value = _as_str(entry.get(name))
        if value:
            return value

    parts = [
        _as_str(entry.get("nameprefix")),
        _as_str(entry.get("firstname")),
        _as_str(entry.get("lastname")),
    ]
    label = " ".join(part for part in parts if part)
    return label or None


def _subject_name(edupage, subject_id) -> str | None:
    return dbi_label(edupage, "subjects", subject_id, "name", "short")


def _teacher_name(edupage, teacher_id) -> str | None:
    return dbi_label(edupage, "teachers", teacher_id, "name", "short")


def _classroom_name(edupage, classroom_id) -> str | None:
    return dbi_label(edupage, "classrooms", classroom_id, "name", "short")


def _school_url(subdomain: str, src: str | None) -> str | None:
    if not src:
        return None
    if src.startswith("http://") or src.startswith("https://"):
        return src
    if src.startswith("//"):
        return f"https:{src}"
    host = f"https://{subdomain}.edupage.org"
    return f"{host}{src}" if src.startswith("/") else f"{host}/{src}"


@dataclass
class HomeworkAttachment:
    """A file attached to homework."""

    name: str
    src: str
    raw: dict = field(default_factory=dict, repr=False)

    def get_url(self, edupage) -> str | None:
        return _school_url(edupage.subdomain, self.src)


@dataclass
class Homework:
    """One homework item from the timeline."""

    homework_id: str | None
    timeline_id: int | None
    title: str
    details: str | None = None
    assigned_at: datetime | None = None
    due_at: datetime | None = None
    subject_id: int | None = None
    subject_name: str | None = None
    teacher_id: int | None = None
    teacher_name: str | None = None
    classroom_id: int | None = None
    classroom_name: str | None = None
    type: str | None = None
    super_id: str | None = None
    test_id: str | None = None
    is_finished: bool = False
    is_done: bool = False
    done_at: datetime | None = None
    is_starred: bool = False
    attachments: list[HomeworkAttachment] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def flag_id(self) -> str | None:
        """The ``homeworkid`` value used by EduPage's flag endpoint."""

        if self.timeline_id is None:
            return None
        return f"timeline:{self.timeline_id}"

    @property
    def is_overdue(self) -> bool:
        return bool(
            self.due_at is not None
            and not self.is_done
            and self.due_at.date() < date.today()
        )


def _parse_attachments(container, subdomain: str) -> list[HomeworkAttachment]:
    """Parse the ``attachements`` map/array EduPage uses on timeline items."""

    if not isinstance(container, dict):
        return []

    entries = (
        container.get("attachements")
        or container.get("attachments")
        or container.get("files")
    )

    output: list[HomeworkAttachment] = []

    def add(name, src, raw=None):
        src = _as_str(src)
        if not src:
            return
        output.append(
            HomeworkAttachment(
                name=_as_str(name) or src.rsplit("/", 1)[-1] or "attachment",
                src=src,
                raw=raw if isinstance(raw, dict) else {},
            )
        )

    if isinstance(entries, dict):
        for src, name in entries.items():
            add(name, src, {"name": name})
    elif isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("src") or entry.get("file"):
                add(entry.get("name"), entry.get("src") or entry.get("file"), entry)
            else:
                for src, name in entry.items():
                    add(name, src, entry)

    # De-duplicate by source path, preserving order.
    seen = set()
    unique = []
    for attachment in output:
        if attachment.src in seen:
            continue
        seen.add(attachment.src)
        unique.append(attachment)
    return unique


def _decode_json_response(text: str):
    if text is None:
        return None
    try:
        decoded = RequestData.decode_response(text)
    except Exception:
        decoded = text
    if decoded is None:
        return None
    decoded = decoded.strip()
    if not decoded or decoded == "0":
        return None
    try:
        return json.loads(decoded)
    except (TypeError, ValueError):
        return None


class Homeworks(Module):
    """Read homework and change its done/starred state."""

    def _host(self) -> str:
        return f"https://{self.edupage.subdomain}.edupage.org"

    def _get_user_props(self, response_data: dict) -> dict:
        props = response_data.get("timelineUserProps")
        if isinstance(props, dict):
            return props

        data = getattr(self.edupage, "data", None) or {}
        cached = data.get("userProps") if isinstance(data, dict) else None
        return cached if isinstance(cached, dict) else {}

    def _parse_item(self, item: dict, user_props: dict) -> Homework | None:
        data = _json_dict(item.get("data"))
        title = (
            _as_str(data.get("nazov"))
            or _as_str(data.get("title"))
            or _as_str(item.get("text"))
        )
        if not title:
            return None

        timeline_id = _as_int(item.get("timelineid"))
        props = user_props.get(str(timeline_id), {})
        if not isinstance(props, dict):
            props = {}

        done_at = parse_datetime(props.get("doneMaxCas"))
        is_starred = str(props.get("starred")) == "1"

        subject_id = _as_int(data.get("predmetid") or item.get("predmetid"))
        teacher_id = _as_int(data.get("ucitelid") or item.get("ucitelid"))
        classroom_id = _as_int(data.get("classroomid") or item.get("classroomid"))

        due_at = parse_datetime(data.get("date") or data.get("datetimefrom"))
        assigned_at = parse_datetime(data.get("datetimefrom") or data.get("datefrom"))

        timeline_attachments = _parse_attachments(data, self.edupage.subdomain)
        if not timeline_attachments:
            timeline_attachments = _parse_attachments(
                data.get("moredata"), self.edupage.subdomain
            )

        return Homework(
            homework_id=_as_str(data.get("homeworkid") or item.get("homeworkid")),
            timeline_id=timeline_id,
            title=title,
            details=_as_str(data.get("details") or data.get("popis")),
            assigned_at=assigned_at,
            due_at=due_at,
            subject_id=subject_id,
            subject_name=_subject_name(self.edupage, subject_id),
            teacher_id=teacher_id,
            teacher_name=_teacher_name(self.edupage, teacher_id),
            classroom_id=classroom_id,
            classroom_name=_classroom_name(self.edupage, classroom_id),
            type=_as_str(data.get("typ") or item.get("typ")),
            super_id=_as_str(
                data.get("superid") or data.get("e_superid") or item.get("superid")
            ),
            test_id=_as_str(data.get("testid")),
            is_finished=str(data.get("skoncil")) == "1",
            is_done=done_at is not None,
            done_at=done_at,
            is_starred=is_starred,
            attachments=timeline_attachments,
            raw=item,
        )

    @ModuleHelper.logged_in
    def get_homeworks(self, date_from: date | None = None) -> list[Homework]:
        """Get homework assigned or due since ``date_from``.

        Args:
            date_from (Optional[datetime.date]): First day to read. Defaults to
                30 days ago.

        Returns:
            list[Homework]: Homework items, soonest due first.
        """

        if date_from is None:
            date_from = date.today() - timedelta(days=30)

        response = self.edupage.session.post(
            f"{self._host()}/timeline/",
            params=[
                ("module", "todo"),
                ("akcia", "getData"),
                ("filterTab", "homework"),
            ],
            data={"datefrom": date_from.strftime(_DATE_FORMAT)},
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        try:
            payload = response.json()
        except ValueError as error:
            raise RequestError(
                f"EduPage returned invalid homework data: {error}"
            ) from error

        items = payload.get("timelineItems") if isinstance(payload, dict) else None
        if not isinstance(items, list):
            return []

        user_props = self._get_user_props(payload)
        homeworks = [
            homework
            for homework in (
                self._parse_item(item, user_props)
                for item in items
                if isinstance(item, dict)
            )
            if homework is not None
        ]

        homeworks.sort(
            key=lambda homework: (
                homework.due_at is None,
                homework.due_at or datetime.max,
                homework.timeline_id or 0,
            )
        )
        return homeworks

    @ModuleHelper.logged_in
    def get_homework(
        self, homework: Homework | int | str, date_from: date | None = None
    ) -> Homework | None:
        """Find one homework by object, ``homeworkid`` or timeline id."""

        if isinstance(homework, Homework):
            return homework

        wanted = str(homework)
        for candidate in self.get_homeworks(date_from):
            if wanted in {
                str(candidate.homework_id),
                str(candidate.timeline_id),
            }:
                return candidate
        return None

    def _get_etest_data(self, super_id: str) -> dict | None:
        body = RequestData.encode_request_body({"superid": str(super_id)})
        response = self.edupage.session.post(
            f"{self._host()}/elearning/?cmd=EtestCreator&akcia=getResultsData",
            data=body,
            headers={
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Requested-With": "XMLHttpRequest",
                "Referer": f"{self._host()}/",
            },
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        payload = _decode_json_response(response.text)
        return payload if isinstance(payload, dict) else None

    @staticmethod
    def _collect_etest_files(node, output: list[HomeworkAttachment]) -> None:
        if isinstance(node, dict):
            props = node.get("props")
            files = props.get("files") if isinstance(props, dict) else None
            if isinstance(files, list):
                for entry in files:
                    if not isinstance(entry, dict):
                        continue
                    src = _as_str(entry.get("src"))
                    if not src:
                        continue
                    output.append(
                        HomeworkAttachment(
                            name=_as_str(entry.get("name"))
                            or src.rsplit("/", 1)[-1]
                            or "attachment",
                            src=src,
                            raw=entry,
                        )
                    )
            for value in node.values():
                Homeworks._collect_etest_files(value, output)
        elif isinstance(node, list):
            for value in node:
                Homeworks._collect_etest_files(value, output)

    @ModuleHelper.logged_in
    def get_attachments(
        self, homework: Homework | int | str, date_from: date | None = None
    ) -> list[HomeworkAttachment]:
        """Get all files attached to homework, including linked e-test files."""

        homework = self.get_homework(homework, date_from)
        if homework is None:
            return []

        attachments = list(homework.attachments)
        if homework.super_id:
            data = self._get_etest_data(homework.super_id)
            material = data.get("materialData") if isinstance(data, dict) else None
            cards = (
                material.get("cardsData") if isinstance(material, dict) else None
            )
            if isinstance(cards, dict):
                extra: list[HomeworkAttachment] = []
                for card in cards.values():
                    content = card.get("content") if isinstance(card, dict) else None
                    if isinstance(content, str):
                        try:
                            content = json.loads(content)
                        except (TypeError, ValueError):
                            content = None
                    self._collect_etest_files(content, extra)
                attachments.extend(extra)

        seen = set()
        unique = []
        for attachment in attachments:
            if attachment.src in seen:
                continue
            seen.add(attachment.src)
            unique.append(attachment)
        return unique

    @ModuleHelper.logged_in
    def download_attachment(self, attachment: HomeworkAttachment | str) -> bytes:
        """Download one homework attachment (or an attachment path)."""

        url = (
            attachment.get_url(self.edupage)
            if isinstance(attachment, HomeworkAttachment)
            else _school_url(self.edupage.subdomain, str(attachment))
        )
        if not url:
            raise RequestError("The attachment has no download URL")

        response = self.edupage.session.get(url)
        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        return response.content

    @ModuleHelper.logged_in
    def set_done(self, homework: Homework | int | str, done: bool = True) -> bool:
        """Mark homework as done (or not done)."""

        return self._flag(homework, "done", done)

    @ModuleHelper.logged_in
    def set_important(
        self, homework: Homework | int | str, important: bool = True
    ) -> bool:
        """Star (or unstar) homework."""

        return self._flag(homework, "important", important)

    def _flag(self, homework: Homework | int | str, flag: str, value: bool) -> bool:
        if isinstance(homework, Homework):
            homework_id = homework.flag_id
        else:
            text = str(homework)
            homework_id = text if text.startswith("timeline:") else f"timeline:{text}"

        if not homework_id or homework_id == "timeline:None":
            raise ValueError("Homework has no timeline id")

        body = RequestData.encode_request_body(
            {
                "homeworkid": homework_id,
                "flag": flag,
                "value": "1" if value else "0",
            }
        )

        response = self.edupage.session.post(
            f"{self._host()}/timeline/?akcia=homeworkFlag",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        payload = _decode_json_response(response.text)
        return isinstance(payload, dict)