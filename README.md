# `edupage-api` &middot; [![Current version on PyPI](https://img.shields.io/pypi/v/edupage-api)](https://pypi.org/project/edupage-api/) [![Supported Python versions](https://img.shields.io/pypi/pyversions/edupage-api)](https://pypi.org/project/edupage-api/) [![PyPI - Downloads](https://img.shields.io/pypi/dw/edupage-api)](https://pypistats.org/packages/edupage-api) [![CodeFactor](https://www.codefactor.io/repository/github/EdupageAPI/edupage-api/badge)](https://www.codefactor.io/repository/github/EdupageAPI/edupage-api)

This Python library allows easy access to EduPage. It's not a Selenium web scraper. It makes requests directly to EduPage's endpoints and parses the HTML document.

# Installing
__Warning__: Requires Python >= 3.9!

You can install this library using [`pip`](https://pypi.org/project/pip/):

```
pip install edupage-api
```

# Usage

## Login

You can log in easily, it works with any school:

```python
from edupage_api import Edupage
from edupage_api.exceptions import BadCredentialsException, CaptchaException

edupage = Edupage()

try:
    edupage.login("Username", "Password", "Your school's subdomain")
except BadCredentialsException:
    print("Wrong username or password!")
except CaptchaException:
    print("Captcha required!")
```

## News, noticeboard and photo gallery

```python
# The school's news feed (public RSS endpoint) and full articles.
for item in edupage.get_news(limit=10):
    print(item.published, item.title)
    article = edupage.get_news_item(item.news_id)
    print(article.text)

# Noticeboard entries (noticeboard posts, news and new albums).
for post in edupage.get_noticeboard():
    print(post.published, post.kind, post.title or post.text)

# Photo albums and their photos.
albums = edupage.get_photo_albums()
album = edupage.get_photo_album_photos(albums[0])
for photo in album.photos:
    print(photo.url)
edupage.download_photo_album(album, "photos/autumn-trip")
```

## Teacher and room timetables

```python
from datetime import date

day = date.today()

# Every lookup accepts an object, an id, or a (partial) name.
novakova = edupage.find_teacher("novakova")
edupage.get_teacher_timetable(novakova, day)
edupage.get_teacher_timetable("Nováková", day)

edupage.get_classroom_timetable("104", day)
edupage.get_class_timetable("IX", day)
edupage.get_student_timetable("Jan Novák", day)
```

## Direct messages and group chats

`get_chats()` returns both direct messages and group conversations (class,
subject group, ...). A subject group with a profile picture exposes it as
`chat.picture_url`.

```python
# Every conversation: direct messages and groups.
chats = edupage.get_chats()

for chat in chats:
    kind = "DM" if chat.is_direct else "group"
    print(chat.chat_id, kind, chat.name, chat.unread_count)

# Read one conversation (messages, participants, attachments).
window = edupage.get_chat(chats[0].chat_id)
for message in window.messages:
    print(message.sender_name, message.text, message.timestamp)

# Send a text message to a conversation (a DM or a group).
edupage.send_chat_message(window.chat_id, "Hello!")

# Send a direct message to one person; the conversation is reused or created.
classmate = edupage.get_students()[0]
edupage.send_direct_message(classmate, "Hello!")

# Send to a subject group, a class, or a custom group of people.
edupage.send_group_message(["Plan2379"], "Hello class!")
edupage.send_group_message(
    [classmate, "Ucitel-85"], "Hi", name="Project"
)

# Send an attachment (a path, an open file, or an uploaded ChatAttachment).
edupage.send_chat_attachment(window.chat_id, "report.pdf", text="See attached")

# Attach several files at once.
edupage.send_chat_message(
    window.chat_id,
    "Photos from the trip",
    attachments=["photo1.jpg", "photo2.jpg"],
)

# Download what someone sent.
attachment = window.messages[-1].attachments[0]
data = edupage.download_chat_attachment(attachment)

# Profile picture of a subject group (None for DMs / groups without one).
url = edupage.get_chat_group_picture(window)
if url:
    image = edupage.download_chat_group_picture(window)

# Find or create a conversation without sending anything yet.
dm = edupage.create_chat([classmate])
group = edupage.create_chat([classmate, "Ucitel-85"], name="Project")
```

The read calls (`get_chats`, `get_chat`) only read data. `send_chat_message`,
`send_chat_attachment`, `send_direct_message`, `send_group_message` and
`create_chat` change data on EduPage.

## Homework, exams and attendance

```python
# Homework assigned or due in the last 30 days (or pass a date_from).
for homework in edupage.get_homeworks():
    print(homework.subject_name, homework.title, homework.due_at)
    print("done:", homework.is_done, "starred:", homework.is_starred)

# Files attached to homework (including files of a linked e-test).
for attachment in edupage.get_homework_attachments(homework):
    print(attachment.name, attachment.get_url(edupage))

# Download an attachment.
data = edupage.download_homework_attachment(attachment)

# Write actions exist but are not part of the read-only API surface:
edupage.set_homework_done(homework)
edupage.set_homework_important(homework)

# Exams/tests from the timeline.
for exam in edupage.get_upcoming_exams():
    print(exam.date, exam.subject_name, exam.title)

# Per-day absence counts and the read-only absence notes/reasons.
for absence in edupage.get_absences():
    print(absence.day, absence.status, absence.absent_lessons)

for note in edupage.get_absence_notes():
    print(note.date, note.status, note.reason or note.text)

print(edupage.get_absence_summary())
```

## Cloud files, payments and lost and found

```python
# Files in the user's EduPage cloud.
for cloud_file in edupage.cloud_list():
    print(cloud_file.name, cloud_file.get_url(edupage))

# Download one file, or every file into a directory.
edupage.cloud_download_to(cloud_file, "downloads")

# Delete a file from the cloud (changes data on EduPage).
edupage.cloud_delete(cloud_file)

# Payment/finance notifications from the timeline.
for payment in edupage.get_payments():
    print(payment.title, payment.amount, payment.currency, payment.paid)
    print("overdue:", payment.is_overdue)

for payment in edupage.get_unpaid_payments():
    print(payment.title, payment.due_date)

# Lost-and-found notices.
for item in edupage.get_lost_and_found():
    print(item.title, item.location, item.found)

edupage.search_lost_and_found("umbrella")
```

# Documentation
The docs are available [here](https://edupageapi.github.io/edupage-api/)

# I have a problem or an idea!

- If you find any issue with this code, or it doesn't work please, let us know by opening an [issue](https://github.com/EdupageAPI/edupage-api/issues/new/choose)!
- Feel free to suggest any other features! Just open an [issue with the _Feature Request_ tag](https://github.com/EdupageAPI/edupage-api/issues/new?labels=feature+request&template=feature_request.md&title=%5BFeature+request%5D+).
- If you, even better, have fixed the issue, added a new feature, or made something work better, please, open a [pull request](https://github.com/EdupageAPI/edupage-api/compare)!

# Discord
https://discord.gg/fg6zBu9ZAn
