import json
import unittest
from unittest.mock import patch

from edupage_api.chats import (
    Chat,
    ChatAttachment,
    ChatParticipant,
    Chats,
    _parse_datetime,
    _school_url,
    _static_url,
)


class FakeResponse:
    def __init__(self, url="https://example.edupage.org/chat/", text="", data=None):
        self.url = url
        self.status_code = 200
        self.text = text
        self._data = data

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, data=None, files=None, **kwargs):
        self.calls.append({"url": url, "data": data, "files": files})
        return self.responses.pop(0)


class FakeEdupage:
    def __init__(self, session, user_id="Student-832"):
        self.subdomain = "example"
        self.session = session
        self.is_logged_in = True
        self.data = {"userid": user_id}
        self._chat_uidsgn = "0123456789abcdef" * 4

    def get_user_id(self):
        return self.data.get("userid")


class ChatParsingTests(unittest.TestCase):
    def test_extract_props_reads_inline_json(self):
        html = '<script>var props = {"chats": [{"chatid": 1}]};\n</script>'
        self.assertEqual(Chats._extract_props(html)["chats"][0]["chatid"], 1)

    def test_direct_message_detection(self):
        session = FakeSession()
        chats = Chats(FakeEdupage(session))
        chat = chats._parse_chat(
            {
                "chatid": 2651,
                "ucastnici": "Student-441+Student-832",
                "name": "Student Tomáš Zázvorka",
                "pocet_novych": 1,
            }
        )

        self.assertTrue(chat.is_direct)
        self.assertFalse(chat.is_group)
        self.assertEqual(chat.participant_ids, ["Student-441", "Student-832"])
        self.assertEqual(chat.unread_count, 1)

    def test_subject_group_uses_picture_from_dbi(self):
        session = FakeSession()
        chats = Chats(FakeEdupage(session))
        chat = chats._parse_chat(
            {
                "chatid": 3087,
                "ucastnici": "Plan2379",
                "name": "Informatika · IX. třída - 1. skupina",
            },
            {
                "groupsubjects": {
                    "2379": {
                        "img": "/global/pics/elearn/pics/predmety/informatika.jpg"
                    }
                }
            },
        )

        self.assertTrue(chat.is_group)
        self.assertEqual(
            chat.picture_url,
            "https://static.edupage.org/global/pics/elearn/pics/predmety/informatika.jpg",
        )

    def test_group_without_picture_is_none(self):
        session = FakeSession()
        chats = Chats(FakeEdupage(session))
        chat = chats._parse_chat(
            {"chatid": 70, "ucastnici": "Trieda-22+Triedny-22"}, {}
        )

        self.assertTrue(chat.is_group)
        self.assertIsNone(chat.picture_url)

    def test_messages_are_parsed_with_attachments_and_sender_name(self):
        session = FakeSession()
        chats = Chats(FakeEdupage(session))
        participants = {
            "Ucitel-85": ChatParticipant("Ucitel-85", "Jan", "Novák")
        }
        messages = chats._parse_messages(
            [
                {
                    "spravaid": 19537,
                    "chatid": 3087,
                    "userid": "Ucitel-85",
                    "cas": "2026-11-05 07:41:00",
                    "data": "See attached",
                    "moredata": {
                        "attachements": [
                            {
                                "src": "/files/homework.pdf",
                                "name": "homework.pdf",
                                "img_width": 10,
                                "img_height": 20,
                            }
                        ]
                    },
                }
            ],
            participants,
        )

        self.assertEqual(len(messages), 1)
        message = messages[0]
        self.assertEqual(message.message_id, 19537)
        self.assertEqual(message.sender_name, "Jan Novák")
        self.assertEqual(message.timestamp, _parse_datetime("2026-11-05 07:41:00"))
        self.assertEqual(message.attachments[0].src, "/files/homework.pdf")
        self.assertEqual(message.attachments[0].width, 10)

    def test_attachments_from_json_encoded_moredata(self):
        chats = Chats(FakeEdupage(FakeSession()))
        messages = chats._parse_messages(
            [
                {
                    "spravaid": 19191,
                    "chatid": 3087,
                    "userid": "Ucitel-85",
                    "cas": "2026-11-05 07:41:00",
                    "data": "",
                    "moredata": json.dumps(
                        {
                            "attachements": [
                                {
                                    "src": "/elearning/abc",
                                    "name": "image.png",
                                    "img_width": 650,
                                    "img_height": 435,
                                }
                            ]
                        }
                    ),
                }
            ],
        )

        self.assertEqual(len(messages), 1)
        attachment = messages[0].attachments[0]
        self.assertEqual(attachment.src, "/elearning/abc")
        self.assertEqual(attachment.name, "image.png")
        self.assertEqual((attachment.width, attachment.height), (650, 435))

    def test_attachments_from_invalid_moredata_are_ignored(self):
        self.assertEqual(Chats._parse_attachments("not json"), [])

    def test_url_helpers(self):
        self.assertEqual(
            _school_url("example", "/files/a.png"),
            "https://example.edupage.org/files/a.png",
        )
        self.assertEqual(
            _static_url("example", "/global/pics/a.png"),
            "https://static.edupage.org/global/pics/a.png",
        )
        self.assertEqual(
            _static_url("example", "/files/a.png"),
            "https://example.edupage.org/files/a.png",
        )


class ChatSendingTests(unittest.TestCase):
    def test_send_message_builds_sync_action(self):
        session = FakeSession(FakeResponse(data={"actionsRes": {}}))
        edupage = FakeEdupage(session)
        chats = Chats(edupage)

        result = chats.send_message(3087, "Hello class")

        self.assertTrue(result.accepted)
        self.assertEqual(len(session.calls), 1)
        call = session.calls[0]
        self.assertIn("/chat/slow?cmd=ChatList&t=&e=example", call["url"])
        self.assertEqual(call["data"]["akcia"], "sync")
        self.assertEqual(call["data"]["uid"], "Student-832")
        self.assertEqual(call["data"]["uidsgn"], edupage._chat_uidsgn)

        actions = json.loads(call["data"]["actions"])
        self.assertEqual(len(actions), 1)
        key, action = next(iter(actions.items()))
        self.assertTrue(key.startswith("chatsprava_"))
        self.assertEqual(action["type"], "chatsprava")
        self.assertEqual(action["chatid"], 3087)
        self.assertEqual(action["text"], "Hello class")
        self.assertEqual(action["key"], key)
        self.assertNotIn("moredata", action)

    def test_send_message_with_attachment(self):
        class AckSession(FakeSession):
            def post(self, url, data=None, files=None, **kwargs):
                self.calls.append({"url": url, "data": data, "files": files})
                key = next(iter(json.loads(data["actions"])))
                return FakeResponse(
                    data={
                        "status": "ok",
                        "actionsRes": {key: {"spravaid": 99}},
                    }
                )

        session = AckSession()
        edupage = FakeEdupage(session)
        chats = Chats(edupage)

        attachment = ChatAttachment(
            src="/files/photo.jpg", name="photo.jpg", width=100, height=50
        )
        result = chats.send_message(2651, "", [attachment])

        action = json.loads(session.calls[0]["data"]["actions"])
        payload = next(iter(action.values()))
        self.assertEqual(
            payload["moredata"]["attachements"][0],
            {
                "src": "/files/photo.jpg",
                "name": "photo.jpg",
                "img_width": 100,
                "img_height": 50,
            },
        )
        self.assertEqual(result.message_id, 99)

    def test_send_message_requires_text_or_attachment(self):
        chats = Chats(FakeEdupage(FakeSession()))
        with self.assertRaises(ValueError):
            chats.send_message(1, "   ")

    def test_create_chat_reuses_existing_conversation(self):
        session = FakeSession()
        chats = Chats(FakeEdupage(session))
        existing = Chat(
            chat_id=2651,
            name="Student Tomáš Zázvorka",
            ucastnici="Student-441+Student-832",
            participant_ids=["Student-441", "Student-832"],
            is_direct=True,
        )

        with patch.object(Chats, "get_chats", return_value=[existing]):
            chat = chats.create_chat(["Student-832", "Student-441"])

        self.assertIs(chat, existing)
        self.assertEqual(session.calls, [])

    def test_create_chat_posts_new_chat_request(self):
        session = FakeSession(FakeResponse(data={"chatid": 4242}))
        chats = Chats(FakeEdupage(session))

        with patch.object(Chats, "get_chats", return_value=[]):
            chat = chats.create_chat(["Student-441"], name="Hi")

        self.assertEqual(chat.chat_id, 4242)
        self.assertTrue(chat.is_direct)
        self.assertEqual(
            session.calls[0]["url"],
            "https://example.edupage.org/chat/?cmd=NewChat",
        )
        self.assertEqual(
            session.calls[0]["data"],
            {
                "ucastnici": "Student-441",
                "akcia": "getChatId",
                "nazov": "Hi",
                "editChatid": "",
            },
        )

    def test_get_chat_uses_cached_dbi_for_group_picture(self):
        window = {
            "chatid": 3087,
            "chats": [
                {"chatid": 3087, "ucastnici": "Plan2379", "name": "Informatika"}
            ],
            "info": {
                "ucastnici": {
                    "Ucitel-85": {"firstname": "Jan", "lastname": "Novák"}
                }
            },
            "messages": [
                {
                    "spravaid": 1,
                    "chatid": 3087,
                    "userid": "Ucitel-85",
                    "cas": "2026-11-05 07:41:00",
                    "data": "Ahoj",
                }
            ],
        }
        html = "var props = " + json.dumps(window) + ";"
        session = FakeSession(FakeResponse(text=html))
        edupage = FakeEdupage(session)
        edupage._chat_dbi = {
            "groupsubjects": {
                "2379": {"img": "/global/pics/elearn/pics/predmety/informatika.jpg"}
            }
        }

        result = Chats(edupage).get_chat(3087)

        self.assertEqual(result.chat_id, 3087)
        self.assertEqual(len(result.messages), 1)
        self.assertEqual(result.messages[0].sender_name, "Jan Novák")
        self.assertEqual(
            result.picture_url,
            "https://static.edupage.org/global/pics/elearn/pics/predmety/informatika.jpg",
        )

    def test_account_tokens_are_normalised(self):
        from edupage_api.chats import _chat_id_for_account
        from edupage_api.people import EduAccount, EduAccountType, EduStudent, Gender

        teacher = EduAccount(
            person_id=7,
            name="Teacher",
            gender=Gender.MALE,
            in_school_since=None,
            account_type=EduAccountType.TEACHER,
        )
        student = EduStudent(9, "Student", Gender.FEMALE, None, 1, 1)
        student_only = EduStudent(9, "Student", Gender.FEMALE, None, 1, 1)
        student_only.set_student_only(True)

        self.assertEqual(_chat_id_for_account(teacher), "Ucitel-7")
        self.assertEqual(_chat_id_for_account(student), "Student-9")
        self.assertEqual(_chat_id_for_account(student_only), "Student-9")


class ChatConvenienceTests(unittest.TestCase):
    def test_send_direct_message_resolves_conversation(self):
        session = FakeSession(FakeResponse(data={"actionsRes": {}}))
        chats = Chats(FakeEdupage(session))
        chat = Chat(
            chat_id=2651,
            name=None,
            ucastnici="Student-441+Student-832",
            participant_ids=["Student-441", "Student-832"],
            is_direct=True,
        )

        with patch.object(Chats, "create_chat", return_value=chat) as create:
            chats.send_direct_message("Student-441", "Hi")

        create.assert_called_once_with(["Student-441"])
        action = json.loads(session.calls[0]["data"]["actions"])
        payload = next(iter(action.values()))
        self.assertEqual(payload["chatid"], 2651)
        self.assertEqual(payload["text"], "Hi")

    def test_send_group_message_resolves_conversation(self):
        session = FakeSession(FakeResponse(data={"actionsRes": {}}))
        chats = Chats(FakeEdupage(session))
        chat = Chat(
            chat_id=3087,
            name="Informatika",
            ucastnici="Plan2379",
            participant_ids=["Plan2379"],
            is_group=True,
        )

        with patch.object(
            Chats, "create_chat", return_value=chat
        ) as create:
            chats.send_group_message(["Plan2379"], "Hello class")

        create.assert_called_once_with(["Plan2379"], None)
        action = json.loads(session.calls[0]["data"]["actions"])
        payload = next(iter(action.values()))
        self.assertEqual(payload["chatid"], 3087)
        self.assertEqual(payload["text"], "Hello class")


if __name__ == "__main__":
    unittest.main()