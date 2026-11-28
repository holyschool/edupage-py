import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from edupage_api import Edupage
from edupage_api.exceptions import ExpiredSessionException, MissingDataException
from edupage_api.photos import Photo, PhotoAlbum, Photos

GALLERY_SAMPLE = """
<html><body>
  <ul class="photos">
    <li class="noticeboardItem" data-date="2026-11-20">
      <a href="#photos:text/text37:140">
        <img src="/photos/thumb/140.jpg" alt="Autumn trip">
      </a>
      <div class="textContent">Autumn trip</div>
      <div class="descContent">12 photos</div>
    </li>
    <li class="noticeboardItem" data-date="2026-10-05">
      <a href="#photos:text/text37:141">
        <img data-src="/photos/thumb/141.jpg">
      </a>
      <div class="textContent">Sports day</div>
    </li>
  </ul>
</body></html>
"""

LEGACY_GALLERY_SAMPLE = """
<html><body>
  <ul class="skgdGalleryList">
    <li class="skgdLi"><a href="#photos:text/text37:77">School fair</a></li>
  </ul>
</body></html>
"""

ALBUM_SAMPLE = """
<html><body>
  <div class="photos-album">
    <div class="photos-photoThumb" data-id="p1">
      <img src="/photos/full/1.jpg" title="First photo">
    </div>
    <div class="photos-photoThumb" data-id="p2">
      <a href="/photos/full/2.jpg"><img data-src="/photos/thumb/2.jpg"></a>
    </div>
  </div>
</body></html>
"""


class PhotoAlbumParsingTests(unittest.TestCase):
    def test_current_gallery_markup(self):
        albums = Photos.parse_albums(GALLERY_SAMPLE, "https://example.edupage.org/photos/")

        self.assertEqual(len(albums), 2)
        first = albums[0]
        self.assertEqual(first.album_id, "140")
        self.assertEqual(first.title, "Autumn trip")
        self.assertEqual(first.date, date(2026, 11, 20))
        self.assertEqual(first.cover_url, "/photos/thumb/140.jpg")
        self.assertTrue(first.url.endswith("#photos:text/text37:140"))

    def test_legacy_gallery_markup_is_the_fallback(self):
        albums = Photos.parse_albums(
            LEGACY_GALLERY_SAMPLE, "https://example.edupage.org/photos/"
        )

        self.assertEqual(len(albums), 1)
        self.assertEqual(albums[0].album_id, "77")
        self.assertEqual(albums[0].title, "School fair")

    def test_album_is_not_duplicated_by_the_link_fallback(self):
        albums = Photos.parse_albums(GALLERY_SAMPLE, "https://example.edupage.org/photos/")
        self.assertEqual(len({album.url for album in albums}), len(albums))


class PhotoParsingTests(unittest.TestCase):
    def test_photo_thumbs_are_parsed(self):
        from edupage_api.htmlpage import parse_html

        photos = Photos.parse_photos(
            parse_html(ALBUM_SAMPLE), "https://example.edupage.org/photos/"
        )

        self.assertEqual(len(photos), 2)
        self.assertEqual(photos[0].url, "https://example.edupage.org/photos/full/1.jpg")
        self.assertEqual(photos[0].photo_id, "p1")
        self.assertEqual(photos[0].title, "First photo")
        self.assertEqual(
            photos[1].thumbnail_url,
            "https://example.edupage.org/photos/thumb/2.jpg",
        )

    def test_fallback_uses_image_and_link_urls(self):
        from edupage_api.htmlpage import parse_html

        document = """
        <div><img src="/img/a.png"><a href="/img/b.jpg">B</a>
        <img src="/pics/icon.svg"></div>
        """
        photos = Photos.parse_photos(parse_html(document), "https://example.edupage.org/")

        self.assertEqual(
            [photo.url for photo in photos],
            [
                "https://example.edupage.org/img/a.png",
                "https://example.edupage.org/img/b.jpg",
            ],
        )


class PhotoAlbumFetchingTests(unittest.TestCase):
    def setUp(self):
        self.api = Edupage()
        self.api.is_logged_in = True
        self.api.subdomain = "example"
        self.api.session = Mock()

    def page(self, text, url="https://example.edupage.org/photos/"):
        response = Mock()
        response.status_code = 200
        response.text = text
        response.url = url
        self.api.session.get.return_value = response
        return response

    def test_get_albums_reads_the_gallery_page(self):
        self.page(GALLERY_SAMPLE)

        albums = self.api.get_photo_albums()

        self.assertEqual([album.album_id for album in albums], ["140", "141"])
        self.api.session.get.assert_called_once_with(
            "https://example.edupage.org/photos/"
        )

    def test_get_albums_rejects_empty_gallery(self):
        self.page("<html><body>Nothing here</body></html>")

        with self.assertRaises(MissingDataException):
            self.api.get_photo_albums()

    def test_get_albums_detects_expired_session(self):
        response = Mock()
        response.status_code = 200
        response.url = "https://example.edupage.org/login/"
        response.text = ""
        self.api.session.get.return_value = response

        with self.assertRaises(ExpiredSessionException):
            self.api.get_photo_albums()

    def test_get_album_photos_fills_the_album(self):
        self.page(ALBUM_SAMPLE)

        album = self.api.get_photo_album_photos("#photos:text/text37:140")

        self.assertEqual(album.album_id, "140")
        self.assertEqual(len(album.photos), 2)

    def test_download_album_writes_numbered_files(self):
        self.page(ALBUM_SAMPLE, url="https://example.edupage.org/photos/full/1.jpg")

        album = PhotoAlbum(
            url="#photos:text/text37:140",
            album_id="140",
            photos=[Photo(url="/photos/full/1.jpg")],
        )

        response = Mock()
        response.status_code = 200
        response.content = b"jpeg-bytes"
        self.api.session.get.return_value = response

        with TemporaryDirectory() as directory:
            written = self.api.download_photo_album(album, directory)

            self.assertEqual([path.name for path in written], ["0001.jpg"])
            self.assertEqual(Path(written[0]).read_bytes(), b"jpeg-bytes")


if __name__ == "__main__":
    unittest.main()