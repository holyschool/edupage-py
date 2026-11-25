"""Read-only access to EduPage subject plans (curricula).

This module only uses the ``getData`` read endpoints of the ``elearning``
application. It never calls actions that change the plan (for example
``setPrebranaTema``), so it is safe to use on a normal school account.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any

from edupage_api.compression import RequestData
from edupage_api.dbi import DbiHelper
from edupage_api.exceptions import Base64DecodeError, RequestError
from edupage_api.module import Module, ModuleHelper


class PlanMaterialType(IntEnum):
    """Type of a material attached to a plan topic (``testyp``/``etestType``)."""

    TEST = 0
    PRESENTATION = 1
    HOMEWORK = 2
    PROJECT = 3
    EXAM = 4


@dataclass
class CoursePlan:
    plan_id: int | None
    subject: str | None
    class_name: str | None
    teachers: list[str]
    full_name: str | None = None
    predmet_id: int | None = None
    trieda_id: int | None = None
    school_year: int | None = None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class PlanMaterial:
    object_id: str | None
    topic_id: int | None
    kind: str | None
    material_type: PlanMaterialType | int | None
    name: str | None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class PlanMaterialFile:
    name: str
    src: str
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class PlanTopic:
    topic_id: int | None
    name: str
    chapter_id: int | None
    done: bool
    planned_lessons: int | None
    taught_lessons: int | None
    last_taught: str | None
    taught_hours: Any
    materials: list[PlanMaterial] = field(default_factory=list)
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class PlanChapter:
    chapter_id: int | None
    name: str | None
    num_cards: int | None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class CurriculumPlan:
    plan_id: int | None
    topics: list[PlanTopic]
    chapters: list[PlanChapter]
    raw: dict = field(default_factory=dict, repr=False)


def _first_value(mapping: dict, *keys: str) -> Any:
    if not isinstance(mapping, dict):
        return None

    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]

    return None


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None

    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value

    if isinstance(value, (int, float)):
        return value != 0

    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "y", "ano", "áno"}

    return False


def _as_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _iter_items(value: Any):
    """Normalise a list or an id-keyed mapping into plain dicts."""

    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                yield item
    elif isinstance(value, dict):
        for key, item in value.items():
            if isinstance(item, dict):
                item = dict(item)
                item.setdefault("id", key)
                yield item


def _parse_label(value: Any) -> str | None:
    if isinstance(value, dict):
        return _as_str(
            _first_value(value, "name", "nazov", "title", "short", "skratka")
        )

    return _as_str(value)


def _parse_teachers(value: Any) -> list[str]:
    if value is None:
        return []

    if isinstance(value, str):
        for separator in (";", "·"):
            value = value.replace(separator, ",")

        return [
            name.strip()
            for name in value.split(",")
            if name.strip()
        ]

    if isinstance(value, dict):
        value = list(value.values())

    if not isinstance(value, list):
        return []

    teachers = []
    for teacher in value:
        if isinstance(teacher, str):
            teachers.append(teacher)
            continue

        if not isinstance(teacher, dict):
            continue

        name = _first_value(teacher, "name", "fullname", "fullName")
        if not name:
            first = _first_value(teacher, "firstname", "firstName", "meno") or ""
            last = _first_value(teacher, "lastname", "lastName", "priezvisko") or ""
            name = f"{first} {last}".strip()

        if name:
            teachers.append(str(name))

    return teachers


def _parse_material_type(value: Any) -> PlanMaterialType | int | None:
    number = _as_int(value)
    if number is None:
        return None

    try:
        return PlanMaterialType(number)
    except ValueError:
        return number


def _collect_material_files(node: Any, files: list, seen: set) -> None:
    if isinstance(node, str):
        text = node.strip()
        if not text.startswith(("{", "[")):
            return

        try:
            node = json.loads(text)
        except json.JSONDecodeError:
            return

    if isinstance(node, dict):
        if node.get("widgetClass") == "FileETestWidget":
            props = node.get("props")
            if isinstance(props, dict):
                for item in props.get("files") or []:
                    if not isinstance(item, dict):
                        continue

                    src = item.get("src")
                    if not isinstance(src, str) or not src:
                        continue

                    name = str(item.get("name") or "file")
                    key = (src, name)
                    if key in seen:
                        continue

                    seen.add(key)
                    files.append(PlanMaterialFile(name=name, src=src, raw=item))

        for value in node.values():
            _collect_material_files(value, files, seen)
    elif isinstance(node, list):
        for value in node:
            _collect_material_files(value, files, seen)


def extract_material_files(material: dict) -> list[PlanMaterialFile]:
    """Find the files attached inside a material's card widgets."""

    files: list[PlanMaterialFile] = []
    _collect_material_files(material.get("cardsData") or {}, files, set())

    return files


class Plans(Module):
    """Read subject plans, their topics and the materials attached to them."""

    @property
    def _elearning_url(self) -> str:
        return f"https://{self.edupage.subdomain}.edupage.org/elearning/"

    def _send(self, url: str, body: str, headers: dict) -> dict | list | None:
        response = self.edupage.session.post(url, data=body, headers=headers)

        text = response.text
        if not text or not text.strip():
            return None

        try:
            decoded = RequestData.decode_response(text)
        except Base64DecodeError:
            return None

        if not decoded or not decoded.strip():
            return None

        try:
            payload = json.loads(decoded)
        except json.JSONDecodeError:
            return None

        return payload if isinstance(payload, (dict, list)) else None

    def _request(
        self,
        cmd: str,
        form: dict,
        *expected_keys: str,
        action: str = "getData",
    ) -> dict | list:
        url = f"{self._elearning_url}?cmd={cmd}&akcia={action}"
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        form = {key: "" if value is None else str(value) for key, value in form.items()}

        # EduPage sometimes answers with a valid but useless JSON object (for
        # example an empty one) when the body is not eqap/eqz-encoded, so a
        # successful parse alone is not enough: require one of the keys the
        # command is supposed to return, and retry with the encoded body.
        payload = None
        encoders = (
            ModuleHelper.encode_form_data,
            RequestData.encode_request_body,
        )

        for encode in encoders:
            candidate = self._send(url, encode(form), headers)
            if candidate is None:
                continue

            payload = candidate
            if not expected_keys:
                return candidate

            if any(self._extract(candidate, key) is not None for key in expected_keys):
                return candidate

        if payload is not None:
            return payload

        raise RequestError(f"Edupage returned an unreadable response for {cmd}.")

    @staticmethod
    def _extract(payload: dict | list, key: str) -> Any:
        if isinstance(payload, list):
            return payload if key in {"courses", "plans", "objekty"} else None

        if key in payload:
            return payload[key]

        for wrapper in ("data", "result", "response"):
            nested = payload.get(wrapper)
            if isinstance(nested, dict) and key in nested:
                return nested[key]

        return None

    def _parse_course(self, raw: dict) -> CoursePlan:
        teachers = _parse_teachers(_first_value(raw, "teachers", "ucitelia"))

        if not teachers:
            teacher_ids = _first_value(raw, "ucitelids")
            if isinstance(teacher_ids, list) and isinstance(self.edupage.data, dict):
                dbi = DbiHelper(self.edupage)
                teachers = [
                    name
                    for name in (
                        dbi.fetch_teacher_name(teacher_id)
                        for teacher_id in teacher_ids
                    )
                    if name
                ]

        if not teachers:
            teachers = _parse_teachers(_first_value(raw, "menaUcitelov"))

        return CoursePlan(
            plan_id=_as_int(_first_value(raw, "planid", "planId", "id")),
            subject=_parse_label(
                _first_value(
                    raw, "predmetMeno", "subject", "predmet", "predmet_meno"
                )
            ),
            class_name=_parse_label(
                _first_value(raw, "triedaMeno", "class", "trieda", "className")
            ),
            teachers=teachers,
            full_name=_as_str(_first_value(raw, "name", "nazov")),
            predmet_id=_as_int(_first_value(raw, "predmetid", "predmetId")),
            trieda_id=_as_int(_first_value(raw, "triedaid", "triedaId")),
            school_year=_as_int(_first_value(raw, "rok", "year")),
            raw=raw,
        )

    @staticmethod
    def _parse_topic(raw: dict) -> PlanTopic:
        return PlanTopic(
            topic_id=_as_int(_first_value(raw, "titleid", "temaid", "temaId", "id")),
            name=_as_str(_first_value(raw, "name", "nazov", "title", "tema")) or "",
            chapter_id=_as_int(
                _first_value(raw, "gradeid", "chapterid", "chapterId")
            ),
            done=_as_bool(_first_value(raw, "done", "oducena", "taught")),
            planned_lessons=_as_int(
                _first_value(raw, "plannedLessons", "planovaneHodiny")
            ),
            taught_lessons=_as_int(
                _first_value(raw, "taughtLessons", "oduceneHodinyPocet")
            ),
            last_taught=_as_str(
                _first_value(raw, "lastTaught", "posledneOducene")
            ),
            taught_hours=_first_value(raw, "oduceneHodiny") or [],
            raw=raw,
        )

    @staticmethod
    def _parse_chapter(raw: dict) -> PlanChapter:
        return PlanChapter(
            chapter_id=_as_int(
                _first_value(raw, "gradeid", "chapterid", "chapterId", "id")
            ),
            name=_as_str(_first_value(raw, "name", "nazov", "title")),
            num_cards=_as_int(_first_value(raw, "numCards", "pocetKariet")),
            raw=raw,
        )

    @staticmethod
    def _parse_material(raw: dict) -> PlanMaterial:
        return PlanMaterial(
            object_id=_as_str(
                _first_value(raw, "testid", "objektid", "objectid", "id")
            ),
            topic_id=_as_int(_first_value(raw, "temaid", "temaId")),
            kind=_as_str(_first_value(raw, "typ", "type")),
            material_type=_parse_material_type(
                _first_value(raw, "testyp", "etestType", "etesttype")
            ),
            name=_as_str(
                _first_value(raw, "name", "nazov", "title", "testnazov")
            ),
            raw=raw,
        )

    def _bootstrap_plan_id(self) -> int | None:
        """Pick a plan id from the login data.

        PlanBrowser only returns the full ``courses`` list when a ``planid``
        is supplied; without one it answers with just the widget shell.
        """

        data = self.edupage.data if isinstance(self.edupage.data, dict) else {}
        dbi = data.get("dbi") or {}

        plan_ids = dbi.get("planids")
        if isinstance(plan_ids, list) and plan_ids:
            return _as_int(plan_ids[0])

        plans = dbi.get("plans")
        if isinstance(plans, dict) and plans:
            return _as_int(next(iter(plans)))

        if isinstance(plans, list) and plans:
            return _as_int(_first_value(plans[0], "planid", "planId", "id"))

        return None

    @ModuleHelper.logged_in
    def get_plans(self) -> list[CoursePlan] | None:
        """Get all subject plans available to the logged-in user."""

        bootstrap = self._bootstrap_plan_id()
        form = {"planid": bootstrap} if bootstrap is not None else {}

        payload = self._request("PlanBrowser", form, "courses", "plans")
        courses = self._extract(payload, "courses")
        if courses is None:
            courses = self._extract(payload, "plans")

        if courses is None:
            return None

        return [self._parse_course(raw) for raw in _iter_items(courses)]

    @ModuleHelper.logged_in
    def get_plan(
        self, plan_id: int | str, include_materials: bool = False
    ) -> CurriculumPlan | None:
        """Get the topic tree of a single plan, with taught flags."""

        payload = self._request(
            "PlanBrowser",
            {"planid": plan_id},
            "titlesPlan",
            "chaptersPlan",
        )
        topics = self._extract(payload, "titlesPlan")
        chapters = self._extract(payload, "chaptersPlan")

        if topics is None and chapters is None:
            return None

        plan = CurriculumPlan(
            plan_id=_as_int(plan_id),
            topics=[
                self._parse_topic(raw) for raw in _iter_items(topics or [])
            ],
            chapters=[
                self._parse_chapter(raw) for raw in _iter_items(chapters or [])
            ],
            raw=payload,
        )

        if include_materials:
            materials = self.get_plan_materials(plan_id) or []
            by_topic: dict[int | None, list[PlanMaterial]] = {}
            for material in materials:
                by_topic.setdefault(material.topic_id, []).append(material)

            for topic in plan.topics:
                topic.materials = by_topic.get(topic.topic_id, [])

        return plan

    @ModuleHelper.logged_in
    def get_plan_materials(self, plan_id: int | str) -> list[PlanMaterial] | None:
        """Get materials (tests, presentations, ...) attached to a plan's topics."""

        payload = self._request(
            "CompetenceSelector",
            {"subjectid": f"planid:{plan_id}", "planid": plan_id},
            "objekty",
        )
        objects = self._extract(payload, "objekty")

        if objects is None:
            return None

        return [self._parse_material(raw) for raw in _iter_items(objects)]

    @ModuleHelper.logged_in
    def get_material(self, test_id: int | str) -> dict | None:
        """Get the raw ``materialData`` body of a material or presentation."""

        payload = self._request(
            "MaterialPlayer",
            {"testid": test_id},
            "materialData",
            action="getETestData",
        )
        material = self._extract(payload, "materialData")

        return material if isinstance(material, dict) else None

    @ModuleHelper.logged_in
    def get_material_files(self, test_id: int | str) -> list[PlanMaterialFile] | None:
        """Get the files attached to a presentation or material.

        Presentations often carry a real ``.pptx``/``.pdf`` file inside a
        ``FileETestWidget``; those entries are returned here.
        """

        material = self.get_material(test_id)
        if material is None:
            return None

        return extract_material_files(material)

    @ModuleHelper.logged_in
    def download_material_file(self, src: str) -> bytes:
        """Download one file returned by :meth:`get_material_files`."""

        if not src.startswith("/") or src.startswith("//") or "://" in src:
            raise RequestError("Invalid material file path.")

        url = f"https://{self.edupage.subdomain}.edupage.org{src}"
        response = self.edupage.session.get(
            url, stream=True, timeout=(10, 300)
        )

        if response.status_code != 200:
            raise RequestError(
                f"Failed to download the material file (HTTP {response.status_code})."
            )

        return response.content