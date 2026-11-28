"""Direct messages and group chats (EduPage "Chat" / "Správy").

EduPage's web chat is served by the ``/chat/`` endpoints:

* ``POST /chat/?cmd=ChatList`` returns the list of conversations.
* ``POST /chat/?cmd=ChatWindow&chatid=<id>`` returns one conversation with
  its messages and participants.
* ``POST /chat/slow?cmd=ChatList&akcia=sync`` is the data-sync endpoint the
  browser uses to push new messages and attachments.
* ``POST /timeline/?akcia=uploadAtt`` uploads an attachment for a message.
* ``POST /chat/?cmd=NewChat`` resolves/creates a conversation for a set of
  participants.

The list and window endpoints return HTML with an inline ``var props = {...}``
JSON blob. This module parses that blob, so no HTML scraping of the individual
rows is necessary.

The chat list distinguishes conversations by their ``ucastnici`` tokens:

* two plain user tokens (``Student-1+Student-2``) form a direct message,
* ``Plan<id>``, ``Trieda<id>``, ``Triedny<id>``, ``Rodicko<id>``, ``Ucitel*``
  and similar tokens form a group conversation.

Subject groups (``Plan<id>``) can have a profile picture, which is stored as
``dbi.groupsubjects[<id>].img``. It is exposed as :attr:`Chat.picture_url` and
can be downloaded with :meth:`Chats.download_group_picture`.
"""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import IO, Sequence, Union

from edupage_api.exceptions import (
    ExpiredSessionException,
    FailedToUploadFileException,
    InsufficientPermissionsException,
    MissingDataException,
    RequestError,
)
from edupage_api.module import Module, ModuleHelper
from edupage_api.people import EduAccount, EduAccountType

#: Token prefixes that describe a group of people rather than one person.
GROUP_TOKEN_PREFIXES = (
    "Plan",
    "Trieda",
    "StudTrieda",
    "Triedny",
    "Rodicko",
    "Skupina",
    "Kurz",
    "Timeline",
)


@dataclass
class ChatAttachment:
    """A file attached to a chat message."""

    src: str
    name: str | None = None
    width: int | None = None
    height: int | None = None
    raw: dict = field(default_factory=dict, repr=False)

    def get_url(self, edupage) -> str:
        """Return the absolute URL used to download this attachment."""

        return _school_url(edupage.subdomain, self.src)

    def to_moredata(self) -> dict:
        """Build the ``moredata`` entry EduPage expects when sending."""

        entry: dict = {"src": self.src}
        if self.name:
            entry["name"] = self.name
        if self.width is not None:
            entry["img_width"] = self.width
        if self.height is not None:
            entry["img_height"] = self.height
        return entry


@dataclass
class ChatParticipant:
    """One participant of a chat (or one member of a group)."""

    user_id: str
    first_name: str | None = None
    last_name: str | None = None
    email: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def name(self) -> str:
        parts = [self.first_name, self.last_name]
        return " ".join(part for part in parts if part)


@dataclass
class ChatMessage:
    """A single message in a direct message or group chat."""

    message_id: int | None
    chat_id: int | None
    sender_id: str
    text: str
    timestamp: datetime | None
    attachments: list[ChatAttachment] = field(default_factory=list)
    sender_name: str | None = None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class Chat:
    """A direct message or a group conversation from the chat list."""

    chat_id: int
    name: str | None
    ucastnici: str
    participant_ids: list[str]
    last_message_at: datetime | None = None
    last_message_text: str | None = None
    unread_count: int = 0
    is_direct: bool = False
    is_group: bool = False
    picture_url: str | None = None
    closeable: bool = True
    enabled: bool = True
    raw: dict = field(default_factory=dict, repr=False)


@dataclass
class ChatWindow:
    """A single conversation, including its messages and participants."""

    chat_id: int
    chat: Chat | None
    participants: dict[str, ChatParticipant]
    messages: list[ChatMessage]
    last_read: dict[str, datetime | None] = field(default_factory=dict)
    enabled: bool = True
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def picture_url(self) -> str | None:
        """Profile picture of a subject group, if the chat is one."""

        return self.chat.picture_url if self.chat else None


@dataclass
class ChatSendResult:
    """Result of a chat data-sync request."""

    action_key: str
    accepted: bool
    message_id: int | None = None
    response: dict = field(default_factory=dict, repr=False)


def _school_url(subdomain: str, url: str | None) -> str:
    if not url:
        return url or ""

    if url.startswith("http://") or url.startswith("https://"):
        return url

    if url.startswith("//"):
        return f"https:{url}"

    host = f"https://{subdomain}.edupage.org"
    return f"{host}{url}" if url.startswith("/") else f"{host}/{url}"


def _static_url(subdomain: str, url: str | None) -> str | None:
    """Resolve an ``img`` field the same way EduPage's ``staticUrl`` does."""

    if not url:
        return None

    if url.startswith("http://") or url.startswith("https://"):
        return url

    if url.startswith("//"):
        return f"https:{url}"

    if url.startswith("/") and not url.startswith(
        ("/elearn/", "/files/", "/photos/")
    ):
        return f"https://static.edupage.org{url}"

    return _school_url(subdomain, url)


def _parse_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    return ModuleHelper.strptime_or_none(value, "%Y-%m-%d %H:%M:%S")


def _parse_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _is_group_token(token: str) -> bool:
    return token == "Ucitel*" or token.startswith(GROUP_TOKEN_PREFIXES)


def _chat_id_for_account(account: EduAccount) -> str:
    """Translate an :class:`EduAccount` to the token used by chats.

    The people module uses ``Teacher<id>`` / ``StudentOnly<id>`` while chat
    tokens are ``Ucitel-<id>`` / ``Student-<id>``.
    """

    raw = account.get_id()
    if raw.startswith("StudentOnly"):
        return f"Student-{raw[len('StudentOnly'):]}"

    prefix = {
        EduAccountType.TEACHER: "Ucitel",
        EduAccountType.STUDENT: "Student",
        EduAccountType.PARENT: "Rodic",
    }.get(account.account_type, account.account_type.value)
    return f"{prefix}-{account.person_id}"


class Chats(Module):
    """Read and send EduPage direct messages and group chat messages."""

    def _host(self) -> str:
        return f"https://{self.edupage.subdomain}.edupage.org"

    @staticmethod
    def _extract_props(html: str) -> dict:
        match = re.search(r"var\s+props\s*=\s*", html)
        if match is None:
            raise MissingDataException(
                "EduPage did not return the chat data blob (var props)"
            )

        start = html.find("{", match.end())
        if start < 0:
            raise MissingDataException("Malformed chat data blob")

        try:
            props, _ = json.JSONDecoder().raw_decode(html[start:])
        except json.JSONDecodeError as error:
            raise MissingDataException(f"Invalid chat data blob: {error}") from error

        if not isinstance(props, dict):
            raise MissingDataException("Unexpected chat data blob")

        return props

    def _post(self, url: str, data: dict | None = None) -> dict:
        response = self.edupage.session.post(url, data=data)

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in response.url:
            raise ExpiredSessionException(
                "EduPage redirected the chat request to the login page."
            )

        return self._extract_props(response.text)

    def _parse_chat(self, row: dict, dbi: dict | None = None) -> Chat:
        ucastnici = (row.get("ucastnici") or "").strip()
        participant_ids = [token for token in ucastnici.split("+") if token]

        is_direct = (
            len(participant_ids) == 2
            and not any(_is_group_token(token) for token in participant_ids)
        )

        picture_url = None
        if dbi:
            for token in participant_ids:
                if token.startswith("Plan"):
                    group = (dbi.get("groupsubjects") or {}).get(token[4:])
                    if group and group.get("img"):
                        picture_url = _static_url(
                            self.edupage.subdomain, group.get("img")
                        )
                        break

        return Chat(
            chat_id=int(row.get("chatid")),
            name=row.get("name") or row.get("nazov"),
            ucastnici=ucastnici,
            participant_ids=participant_ids,
            last_message_at=_parse_datetime(row.get("posledna_sprava")),
            last_message_text=row.get("posledna_sprava_text"),
            unread_count=_parse_int(row.get("pocet_novych")) or 0,
            is_direct=is_direct,
            is_group=not is_direct,
            picture_url=picture_url,
            closeable=bool(row.get("closeable", True)),
            enabled=not bool(row.get("disabled")),
            raw=row,
        )

    @staticmethod
    def _parse_participant(user_id: str, row: dict) -> ChatParticipant:
        return ChatParticipant(
            user_id=user_id,
            first_name=row.get("firstname"),
            last_name=row.get("lastname"),
            email=row.get("email"),
            raw=row,
        )

    @staticmethod
    def _parse_attachments(moredata: dict | str | None) -> list[ChatAttachment]:
        if not moredata:
            return []

        if isinstance(moredata, str):
            try:
                moredata = json.loads(moredata)
            except json.JSONDecodeError:
                return []

        if not isinstance(moredata, dict):
            return []

        entries = moredata.get("attachements") or moredata.get("attachments") or []
        attachments = []
        for entry in entries:
            src = entry.get("src") or entry.get("file")
            if not src:
                continue
            attachments.append(
                ChatAttachment(
                    src=src,
                    name=entry.get("name"),
                    width=_parse_int(entry.get("img_width")),
                    height=_parse_int(entry.get("img_height")),
                    raw=entry,
                )
            )

        return attachments

    def _parse_messages(
        self,
        rows,
        participants: dict[str, ChatParticipant] | None = None,
    ) -> list[ChatMessage]:
        if isinstance(rows, dict):
            rows = list(rows.values())
        elif rows is None:
            rows = []

        participants = participants or {}
        messages = []
        for row in rows:
            if not isinstance(row, dict):
                continue

            sender_id = row.get("userid") or ""
            sender = participants.get(sender_id)
            messages.append(
                ChatMessage(
                    message_id=_parse_int(row.get("spravaid")),
                    chat_id=_parse_int(row.get("chatid")),
                    sender_id=sender_id,
                    text=row.get("data") or "",
                    timestamp=_parse_datetime(
                        row.get("cas") or row.get("timestamp")
                    ),
                    attachments=self._parse_attachments(row.get("moredata")),
                    sender_name=sender.name if sender else None,
                    raw=row,
                )
            )

        messages.sort(
            key=lambda message: (
                message.timestamp is None,
                message.timestamp or datetime.min,
                message.message_id or 0,
            )
        )
        return messages

    def _get_dbi(self) -> dict:
        """Return the chat ``dbi`` table, cached across calls.

        ``ChatList`` embeds ``dbi`` (including ``groupsubjects`` and their
        ``img``), while ``ChatWindow`` does not, so the list response is used
        as the fallback when resolving a chat window's group picture.
        """

        cached = getattr(self.edupage, "_chat_dbi", None)
        if cached:
            return cached

        props = self._post(f"{self._host()}/chat/?cmd=ChatList")
        dbi = props.get("dbi") or {}
        self.edupage._chat_dbi = dbi
        return dbi

    @ModuleHelper.logged_in
    def get_chats(self) -> list[Chat]:
        """Get every direct message and group conversation.

        Returns:
            list[Chat]: Conversations from ``/chat/?cmd=ChatList``.
        """

        props = self._post(f"{self._host()}/chat/?cmd=ChatList")
        dbi = props.get("dbi") or {}
        if dbi:
            self.edupage._chat_dbi = dbi

        return [
            self._parse_chat(row, dbi)
            for row in (props.get("chats") or [])
            if isinstance(row, dict)
        ]

    @ModuleHelper.logged_in
    def get_chat(self, chat_id: int | str) -> ChatWindow:
        """Get one conversation with its messages and participants.

        Args:
            chat_id (Union[int, str]): A ``chatid`` from :meth:`get_chats`.

        Returns:
            ChatWindow: The conversation.
        """

        chat_id = int(chat_id)
        props = self._post(
            f"{self._host()}/chat/?cmd=ChatWindow&chatid={chat_id}"
        )

        chats = props.get("chats") or []
        dbi = props.get("dbi") or self._get_dbi()
        chat = None
        for row in chats:
            if isinstance(row, dict) and _parse_int(row.get("chatid")) == chat_id:
                chat = self._parse_chat(row, dbi)
                break
        if chat is None and chats and isinstance(chats[0], dict):
            chat = self._parse_chat(chats[0], dbi)

        info = props.get("info") or {}
        participants = {
            user_id: self._parse_participant(user_id, row)
            for user_id, row in (info.get("ucastnici") or {}).items()
            if isinstance(row, dict)
        }

        messages = self._parse_messages(props.get("messages"), participants)
        last_read = {
            user_id: _parse_datetime(value)
            for user_id, value in (props.get("lastReadByUser") or {}).items()
        }

        return ChatWindow(
            chat_id=chat_id,
            chat=chat,
            participants=participants,
            messages=messages,
            last_read=last_read,
            enabled=bool(info.get("enabled", True)),
            raw=props,
        )

    @ModuleHelper.logged_in
    def get_messages(self, chat_id: int | str) -> list[ChatMessage]:
        """Get only the messages of one conversation."""

        return self.get_chat(chat_id).messages

    def _get_uidsgn(self) -> str:
        cached = getattr(self.edupage, "_chat_uidsgn", None)
        if cached:
            return cached

        if isinstance(self.edupage.data, dict) and self.edupage.data.get("uidsgn"):
            return str(self.edupage.data["uidsgn"])

        response = self.edupage.session.get(f"{self._host()}/user/")
        if "/login/" in response.url:
            raise ExpiredSessionException(
                "EduPage redirected the session request to the login page."
            )

        marker = '"uidsgn"'
        index = response.text.find(marker)
        signature = None
        if index >= 0:
            tail = response.text[index + len(marker) :]
            colon = tail.find(":")
            if colon >= 0:
                try:
                    value, _ = json.JSONDecoder().raw_decode(tail[colon + 1 :].lstrip())
                    if isinstance(value, str):
                        signature = value
                except json.JSONDecodeError:
                    signature = None

        if not signature:
            match = re.search(r'"uidsgn"\s*:\s*"([0-9a-fA-F]+)"', response.text)
            signature = match.group(1) if match else None

        if not signature:
            raise MissingDataException(
                "Could not read the chat signature (uidsgn) from EduPage"
            )

        self.edupage._chat_uidsgn = signature
        return signature

    def _get_uid(self) -> str:
        user_id = self.edupage.get_user_id()
        if user_id:
            return user_id

        chats = self.get_chats()
        for chat in chats:
            row_user = chat.raw.get("userid")
            if row_user:
                return row_user

        raise MissingDataException("Could not determine the logged-in user id")

    def _sync_action(self, action: dict) -> ChatSendResult:
        randid = secrets.token_hex(10)
        key = f"{action.get('type', 'chatsprava')}_{randid}"
        action["randid"] = randid
        action["key"] = key

        post_data = {
            "akcia": "sync",
            "openedChats": "",
            "uid": self._get_uid(),
            "uidsgn": self._get_uidsgn(),
            "actions": json.dumps({key: action}, separators=(",", ":"), ensure_ascii=False),
        }

        url = (
            f"{self._host()}/chat/slow?cmd=ChatList&t=&e={self.edupage.subdomain}"
        )
        response = self.edupage.session.post(url, data=post_data)

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in response.url:
            raise ExpiredSessionException(
                "EduPage redirected the chat request to the login page."
            )

        try:
            payload = response.json()
        except ValueError as error:
            raise RequestError(f"EduPage returned invalid chat data: {error}") from error

        if not isinstance(payload, dict):
            raise RequestError("EduPage returned an unexpected chat response")

        if payload.get("status") == "insufficient_privileges":
            raise InsufficientPermissionsException()

        actions_res = payload.get("actionsRes") or {}
        accepted = True
        if actions_res and key not in actions_res:
            accepted = False

        message_id = None
        result = actions_res.get(key)
        if isinstance(result, dict):
            for candidate in ("spravaid", "id", "messageid"):
                message_id = _parse_int(result.get(candidate))
                if message_id is not None:
                    break
        elif isinstance(result, bool):
            message_id = None
        elif isinstance(result, (int, str)):
            message_id = _parse_int(result)

        return ChatSendResult(
            action_key=key,
            accepted=accepted,
            message_id=message_id,
            response=payload,
        )

    @ModuleHelper.logged_in
    def upload_attachment(
        self, file: Union[str, Path, IO]
    ) -> ChatAttachment:
        """Upload a file so it can be attached to a chat message.

        Args:
            file (Union[str, Path, IO]): A path or an open binary file object.

        Returns:
            ChatAttachment: The uploaded attachment.
        """

        close = False
        name = None
        if isinstance(file, (str, Path)):
            path = Path(file)
            name = path.name
            handle = path.open("rb")
            close = True
        else:
            handle = file
            name = getattr(file, "name", None)

        try:
            files = {"att": (name or "attachment", handle)}
            response = self.edupage.session.post(
                f"{self._host()}/timeline/?akcia=uploadAtt", files=files
            )
        finally:
            if close:
                handle.close()

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in response.url:
            raise ExpiredSessionException(
                "EduPage redirected the upload request to the login page."
            )

        try:
            payload = response.json()
        except ValueError as error:
            raise RequestError(
                f"EduPage returned invalid upload data: {error}"
            ) from error

        if payload.get("status") != "ok":
            raise FailedToUploadFileException(payload)

        data = payload.get("data") or {}
        src = data.get("file")
        if not src:
            raise FailedToUploadFileException(payload)

        return ChatAttachment(
            src=src,
            name=data.get("name") or name,
            width=_parse_int(data.get("img_width")),
            height=_parse_int(data.get("img_height")),
            raw=data,
        )

    @ModuleHelper.logged_in
    def send_message(
        self,
        chat_id: Chat | ChatWindow | int | str,
        text: str = "",
        attachments: Sequence[Union[ChatAttachment, str, Path, IO]] | None = None,
    ) -> ChatSendResult:
        """Send a message to a direct message or a group chat.

        Args:
            chat_id (Union[Chat, ChatWindow, int, str]): A ``chatid`` (or a
                :class:`Chat`/:class:`ChatWindow`) from :meth:`get_chats`.
            text (str): Message text. May be empty when attaching files.
            attachments (Optional[Sequence]): Attachments as
                :class:`ChatAttachment` objects, paths or open binary files.
                Paths and file objects are uploaded automatically.

        Returns:
            ChatSendResult: The server's sync response.
        """

        if isinstance(chat_id, (Chat, ChatWindow)):
            chat_id = chat_id.chat_id

        uploaded: list[ChatAttachment] = []
        for attachment in attachments or []:
            if isinstance(attachment, ChatAttachment):
                uploaded.append(attachment)
            else:
                uploaded.append(self.upload_attachment(attachment))

        if not (text or "").strip() and not uploaded:
            raise ValueError("A chat message needs text or an attachment")

        action: dict = {
            "type": "chatsprava",
            "text": text or "",
            "chatid": int(chat_id),
        }
        if uploaded:
            action["moredata"] = {
                "attachements": [item.to_moredata() for item in uploaded]
            }

        return self._sync_action(action)

    @ModuleHelper.logged_in
    def send_attachment(
        self,
        chat_id: Chat | ChatWindow | int | str,
        file: Union[str, Path, IO, ChatAttachment],
        text: str = "",
    ) -> ChatSendResult:
        """Upload and send one attachment (optionally with a caption)."""

        return self.send_message(chat_id, text, [file])

    @ModuleHelper.logged_in
    def send_direct_message(
        self,
        recipient: Union[EduAccount, str],
        text: str = "",
        attachments: Sequence[Union[ChatAttachment, str, Path, IO]] | None = None,
    ) -> ChatSendResult:
        """Send a direct message to one person.

        The existing conversation is reused; if there is none, one is created.

        Args:
            recipient (Union[EduAccount, str]): The other person as an
                :class:`EduAccount` or a raw token such as ``Student-12``.
            text (str): Message text. May be empty when attaching files.
            attachments (Optional[Sequence]): Files to attach.

        Returns:
            ChatSendResult: The server's sync response.
        """

        chat = self.create_chat([recipient])
        return self.send_message(chat, text, attachments)

    @ModuleHelper.logged_in
    def send_group_message(
        self,
        participants: Sequence[Union[EduAccount, str]],
        text: str = "",
        name: str | None = None,
        attachments: Sequence[Union[ChatAttachment, str, Path, IO]] | None = None,
    ) -> ChatSendResult:
        """Send a message to a group conversation.

        The existing conversation is reused; if there is none, one is created.
        Pass several accounts/tokens for a custom group, or a group token such
        as ``Plan2379`` / ``Trieda-22`` for a class or subject group.

        Args:
            participants (Sequence[Union[EduAccount, str]]): Group members or
                a single group token.
            text (str): Message text. May be empty when attaching files.
            name (Optional[str]): Name for a newly created group.
            attachments (Optional[Sequence]): Files to attach.

        Returns:
            ChatSendResult: The server's sync response.
        """

        chat = self.create_chat(participants, name)
        return self.send_message(chat, text, attachments)

    @ModuleHelper.logged_in
    def download_attachment(
        self, attachment: ChatAttachment | str
    ) -> bytes:
        """Download the bytes of a chat attachment."""

        url = (
            attachment.get_url(self.edupage)
            if isinstance(attachment, ChatAttachment)
            else _school_url(self.edupage.subdomain, attachment)
        )

        response = self.edupage.session.get(url)
        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        return response.content

    @ModuleHelper.logged_in
    def get_group_picture(self, chat: Chat | ChatWindow | int | str) -> str | None:
        """Get the profile picture URL of a subject group.

        Only subject groups (``Plan<id>``) have a profile picture. For direct
        messages and other groups this returns ``None``.

        Args:
            chat (Union[Chat, ChatWindow, int, str]): A chat object or chat id.

        Returns:
            Optional[str]: The absolute image URL, if the group has one.
        """

        if isinstance(chat, Chat):
            return chat.picture_url

        if isinstance(chat, ChatWindow):
            return chat.picture_url

        chat_id = int(chat)
        for candidate in self.get_chats():
            if candidate.chat_id == chat_id:
                return candidate.picture_url

        return None

    @ModuleHelper.logged_in
    def download_group_picture(
        self, chat: Chat | ChatWindow | int | str
    ) -> bytes | None:
        """Download the profile picture of a subject group, if it has one."""

        url = self.get_group_picture(chat)
        if not url:
            return None

        response = self.edupage.session.get(url)
        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        return response.content

    @ModuleHelper.logged_in
    def create_chat(
        self,
        participants: Sequence[Union[EduAccount, str]],
        name: str | None = None,
    ) -> Chat:
        """Find or create a conversation for a set of participants.

        For a direct message pass one other account (or its token). For a
        group pass several accounts/tokens; ``Plan``/``Trieda`` tokens can be
        used to target a whole subject group or class.

        Args:
            participants (Sequence[Union[EduAccount, str]]): People or group
                tokens to include.
            name (Optional[str]): Name for a new group conversation.

        Returns:
            Chat: The existing or newly created conversation.
        """

        tokens = sorted(
            {
                _chat_id_for_account(item)
                if isinstance(item, EduAccount)
                else str(item)
                for item in participants
            }
        )
        if not tokens:
            raise ValueError("At least one participant is required")

        ucastnici = "+".join(tokens)

        own_id = self.edupage.get_user_id()
        wanted = sorted(token for token in tokens if token != own_id)
        for chat in self.get_chats():
            existing = sorted(
                token for token in chat.participant_ids if token != own_id
            )
            if existing == wanted:
                return chat

        is_group = any(_is_group_token(token) for token in tokens) or len(tokens) > 2

        data = {
            "ucastnici": ucastnici,
            "akcia": "getChatId",
            "nazov": name or "",
            "editChatid": "",
        }

        response = self.edupage.session.post(
            f"{self._host()}/chat/?cmd=NewChat", data=data
        )

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in response.url:
            raise ExpiredSessionException(
                "EduPage redirected the chat request to the login page."
            )

        try:
            payload = response.json()
        except ValueError as error:
            raise RequestError(
                f"EduPage returned invalid chat data: {error}"
            ) from error

        chat_id = _parse_int(payload.get("chatid"))
        if chat_id is None:
            raise RequestError("EduPage did not return a chat id")

        for chat in self.get_chats():
            if chat.chat_id == chat_id:
                return chat

        return Chat(
            chat_id=chat_id,
            name=name,
            ucastnici=ucastnici,
            participant_ids=tokens,
            is_direct=not is_group,
            is_group=is_group,
            raw={"chatid": chat_id, "ucastnici": ucastnici, "name": name},
        )