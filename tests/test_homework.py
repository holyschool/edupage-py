import json
import unittest
from datetime import date, datetime

from edupage_api.homework import Homework, HomeworkAttachment, Homeworks


class FakeResponse:
    def __init__(self, data=None, text="", content=b"", status_code=200, url=""):
        self._data = data
        self.text = text
        self.content = content
        self.status_code = status_code
        self.url = url

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []
        self.get_calls = []

    def post(self, url, data=None, files=None, params=None, headers=None, **kwargs):
        self.calls.append(
            {
                "url": url,
                "data": data,
                "files": files,
                "params": params,
                "headers": headers,
            }
        )
        return self.responses.pop(0)

    def get(self, url, **kwargs):
        self.get_calls.append({"url": url, "kwargs": kwargs})
        return self.responses.pop(0)


class FakeEdupage:
    def __init__(self, session, user_id="Student-832"):
        self.subdomain = "example"
        self.session = session
        self.is_logged_in = True
        self.gsec_hash = "hash"
        self.data = {
            "userid": user_id,
            "dbi": {
                "subjects": {"12": {"name": "Mathematics", "short": "MAT"}},
                "teachers": {"7": {"firstname": "Jana", "lastname": "Nováková"}},
                "classrooms": {"3": {"name": "Room 104", "short": "104"}},
            },
        }

    def get_user_id(self):
        return self.data.get("userid")


def homework_item(**data):
    payload = {
        "homeworkid": "hw-1",
        "nazov": "Exercise 5",
        "date": "2026-09-20",
        "datetimefrom": "2026-09-10 08:00:00",
        "details": "Pages 10-12",
        "predmetid": "12",
        "ucitelid": "7",
        "classroomid": "3",
        "skoncil": "0",
        "superid": "88",
        "testid": "etest-1",
        "typ": "homework",
        "attachements": {"/files/worksheet.pdf": "worksheet.pdf"},
    }
    payload.update(data)
    return {
        "timelineid": "123",
        "timestamp": "2026-09-10 08:00:00",
        "text": "New homework",
        "typ": "homework",
        "data": json.dumps(payload),
    }


class HomeworkTests(unittest.TestCase):
    def test_get_homeworks_parses_item_and_user_props(self):
        response = FakeResponse(
            data={
                "timelineItems": [homework_item()],
                "timelineUserProps": {
                    "123": {"starred": "1", "doneMaxCas": "2026-09-11 09:00:00"}
                },
            }
        )
        session = FakeSession(response)
        api = FakeEdupage(session)

        homeworks = Homeworks(api).get_homeworks(date(2026, 9, 1))

        self.assertEqual(len(homeworks), 1)
        homework = homeworks[0]
        self.assertEqual(homework.homework_id, "hw-1")
        self.assertEqual(homework.timeline_id, 123)
        self.assertEqual(homework.title, "Exercise 5")
        self.assertEqual(homework.subject_name, "Mathematics")
        self.assertEqual(homework.teacher_name, "Jana Nováková")
        self.assertEqual(homework.classroom_name, "Room 104")
        self.assertEqual(homework.due_at, datetime(2026, 9, 20))
        self.assertEqual(homework.assigned_at, datetime(2026, 9, 10, 8))
        self.assertTrue(homework.is_done)
        self.assertTrue(homework.is_starred)
        self.assertEqual(homework.flag_id, "timeline:123")
        self.assertEqual(homework.attachments[0].name, "worksheet.pdf")

        call = session.calls[0]
        self.assertEqual(
            call["params"],
            [("module", "todo"), ("akcia", "getData"), ("filterTab", "homework")],
        )
        self.assertEqual(call["data"], {"datefrom": "2026-09-01"})

    def test_get_homework_finds_by_id(self):
        response = FakeResponse(
            data={"timelineItems": [homework_item()], "timelineUserProps": {}}
        )
        session = FakeSession(response)
        api = FakeEdupage(session)

        homework = Homeworks(api).get_homework("hw-1", date(2026, 9, 1))

        self.assertIsNotNone(homework)
        self.assertEqual(homework.timeline_id, 123)

    def test_get_attachments_reads_linked_etest_files(self):
        etest = {
            "materialData": {
                "cardsData": {
                    "c1": {
                        "content": json.dumps(
                            {
                                "props": {
                                    "files": [
                                        {
                                            "src": "/files/etest-task.pdf",
                                            "name": "etest-task.pdf",
                                        }
                                    ]
                                }
                            }
                        )
                    }
                }
            }
        }
        response = FakeResponse(text=json.dumps(etest))
        session = FakeSession(response)
        api = FakeEdupage(session)
        homework = Homework(
            homework_id="hw-1",
            timeline_id=123,
            title="Exercise 5",
            super_id="88",
            attachments=[HomeworkAttachment("worksheet.pdf", "/files/worksheet.pdf")],
        )

        attachments = Homeworks(api).get_attachments(homework)

        self.assertEqual(
            [item.name for item in attachments],
            ["worksheet.pdf", "etest-task.pdf"],
        )
        self.assertIn(
            "/elearning/?cmd=EtestCreator&akcia=getResultsData",
            session.calls[0]["url"],
        )

    def test_set_done_posts_flag_request(self):
        response = FakeResponse(text='{"status":"ok"}')
        session = FakeSession(response)
        api = FakeEdupage(session)
        homework = Homework(homework_id="hw-1", timeline_id=123, title="Exercise")

        result = Homeworks(api).set_done(homework)

        self.assertTrue(result)
        call = session.calls[0]
        self.assertEqual(
            call["url"],
            "https://example.edupage.org/timeline/?akcia=homeworkFlag",
        )
        self.assertIn("eqap=", call["data"])

    def test_download_attachment_uses_authenticated_session(self):
        response = FakeResponse(content=b"pdf-bytes")
        session = FakeSession(response)
        api = FakeEdupage(session)
        attachment = HomeworkAttachment("worksheet.pdf", "/files/worksheet.pdf")

        data = Homeworks(api).download_attachment(attachment)

        self.assertEqual(data, b"pdf-bytes")
        self.assertEqual(
            session.get_calls[0]["url"],
            "https://example.edupage.org/files/worksheet.pdf",
        )


if __name__ == "__main__":
    unittest.main()