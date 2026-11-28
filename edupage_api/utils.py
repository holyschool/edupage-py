import json
import unicodedata
import urllib.parse


class GradeUtil:
    def __init__(self, grade_data):
        self.data = grade_data

    def id_to_teacher(self, teacher_id):
        if teacher_id is None:
            return None

        try:
            teachers = self.data.get("ucitelia")

            # This dict contains data about the
            # date when this teacher was employed
            # or when will he/she retire / is planned quit this job
            # (datefrom, dateto)
            teacher = teachers.get(teacher_id)

            teacher_name = teacher.get("firstname") + " " + teacher.get("lastname")
        except AttributeError:
            teacher_name = None

        return teacher_name


class LessonUtil:
    @staticmethod
    def is_online_lesson(lesson):
        # We cannot import from timetables.py because of circular import
        return "EduOnlineLesson" in str(type(lesson))


class IdUtil:
    def __init__(self, data):
        self.data = data
        self.dbi = data.get("dbi")

    def id_to_class(self, c_id):
        if c_id is None:
            return None

        try:
            class_name = self.dbi.get("classes").get(c_id).get("name")
        except AttributeError:
            class_name = None

        return class_name

    def id_to_teacher(self, t_id):
        if t_id is None:
            return None

        try:
            teacher_data = self.dbi.get("teachers").get(t_id)
            teacher_full_name = (
                teacher_data.get("firstname") + " " + teacher_data.get("lastname")
            )
        except:
            teacher_full_name = None

        return teacher_full_name

    def id_to_classroom(self, c_id):
        if c_id is None:
            return None

        try:
            classroom = self.dbi.get("classrooms").get(c_id).get("short")
        except AttributeError:
            classroom = None

        return classroom

    def id_to_subject(self, s_id):
        if s_id is None:
            return s_id

        try:
            subject = self.dbi.get("subjects").get(s_id).get("short")
        except AttributeError:
            subject = None

        return subject


class MatchUtil:
    """Case- and diacritic-insensitive lookup helper."""

    @staticmethod
    def normalize(value) -> str:
        if value is None:
            return ""

        text = unicodedata.normalize("NFKD", str(value))
        text = "".join(
            character for character in text if not unicodedata.combining(character)
        )
        return " ".join(text.casefold().split())

    @staticmethod
    def best_match(items, query, attributes):
        """Return the item whose ``attributes`` best match ``query``.

        Matching prefers an exact (normalized) match, then a value containing
        the query or being contained in it, then all query words appearing in
        the value. ``None`` is returned when nothing matches.
        """

        needle = MatchUtil.normalize(query)
        if not needle:
            return None

        candidates = list(items)

        def values(item):
            for attribute in attributes:
                yield MatchUtil.normalize(getattr(item, attribute, None))

        for item in candidates:
            if any(value == needle for value in values(item)):
                return item

        # Partial matches: prefer the shortest matching value, so that
        # "Jan Novák" beats "Mgr. Jan Novák" only when both match equally.
        best = None
        best_score = None
        for item in candidates:
            for value in values(item):
                if not value:
                    continue

                if needle in value or (len(value) >= 3 and value in needle):
                    if best_score is None or len(value) < best_score:
                        best, best_score = item, len(value)

        if best is not None:
            return best

        words = [word for word in needle.split() if len(word) >= 2]
        if words:
            best = None
            best_score = None
            for item in candidates:
                for value in values(item):
                    if value and all(word in value for word in words):
                        if best_score is None or len(value) < best_score:
                            best, best_score = item, len(value)

            if best is not None:
                return best

        return None


class RequestUtil:
    @staticmethod
    def urlencode(string):
        return urllib.parse.quote(string)

    @staticmethod
    def encode_form_data(data):
        output = ""
        for i, key in enumerate(data.keys(), start=0):
            value = data[key]
            entry = f"{RequestUtil.urlencode(key)}={RequestUtil.urlencode(value)}"

            output += f"&{entry}" if i != 0 else entry
        return output

    @staticmethod
    def encode_attachments(attachments):
        output = {attachment.url: attachment.filename for attachment in attachments}

        return json.dumps(output)
