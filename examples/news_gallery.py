from datetime import date

from edupage_api import Edupage

edupage = Edupage()
edupage.login(
    "Username (or e-mail)",
    "Password",
    "Subdomain of your school (SUBDOMAIN.edupage.org)",
)

# News: the public RSS feed plus full article text.
print("News")
for item in edupage.get_news(limit=10):
    print(f"  {item.published} {item.title}")

if news := edupage.get_news(limit=1):
    article = edupage.get_news_item(news[0].news_id)
    print(f"\n{article.title}\n{article.text}\n")

# Noticeboard: noticeboard posts, news and new photo albums.
print("Noticeboard")
for post in edupage.get_noticeboard():
    print(f"  [{post.kind}] {post.title or post.text}")

# Photo gallery.
print("\nPhoto albums")
albums = edupage.get_photo_albums()
for album in albums:
    print(f"  {album.date} {album.title} ({album.album_id})")

if albums:
    album = edupage.get_photo_album_photos(albums[0])
    print(f"\n{album.title}: {len(album.photos)} photo(s) in the markup")

    for photo in album.photos[:5]:
        print(f"  {photo.url}")

    if album.photos:
        edupage.download_photo_album(album, "photos")

# Teacher / classroom / class / student timetables.
day = date.today()

if teacher := edupage.find_teacher("Nováková"):
    timetable = edupage.get_teacher_timetable(teacher, day)
    print(f"\n{teacher.name} on {day}:")
    for lesson in timetable or []:
        print(f"  [{lesson.period}] {lesson.subject.name if lesson.subject else '?'}")

if room := edupage.find_classroom("104"):
    print(f"\n{room.name} on {day}:")
    for lesson in edupage.get_classroom_timetable(room, day) or []:
        print(f"  [{lesson.period}] {lesson.subject.name if lesson.subject else '?'}")

edupage.logout()