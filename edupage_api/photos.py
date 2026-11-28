"""Read-only access to the EduPage photo gallery (``/photos/``).

EduPage renders the gallery as an HTML page. This module parses the
server-rendered markup: the album list from ``/photos/`` and the photos of an
album from the album's page. Image downloads use the session's cookies, so
photos are fetched exactly like in the browser.

Nothing in this module changes data on EduPage.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from urllib.parse import urljoin, urlparse

from edupage_api.exceptions import (
    ExpiredSessionException,
    MissingDataException,
    RequestError,
)
from edupage_api.htmlpage import Element, parse_html
from edupage_api.module import Module, ModuleHelper

_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".heic")
_ALBUM_HASH = re.compile(r"#photos:", re.IGNORECASE)
_ALBUM_ID = re.compile(r":(\d+)\s*$")
_DATE_PATTERN = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None

    match = _DATE_PATTERN.search(value)
    if not match:
        return None

    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _album_id_from_url(url: str | None) -> str | None:
    if not url:
        return None

    match = _ALBUM_ID.search(url)
    return match.group(1) if match else None


def _image_url(element: Element) -> str | None:
    for attribute in ("data-src", "data-original", "data-lazy-src", "src"):
        value = element.get(attribute)
        if value and not value.startswith("data:"):
            return value

    return None


def _looks_like_image(url: str | None) -> bool:
    if not url:
        return False

    path = urlparse(url).path.lower()
    return path.endswith(_IMAGE_EXTENSIONS)


@dataclass
class Photo:
    """A single photo of a gallery album."""

    url: str
    photo_id: str | None = None
    thumbnail_url: str | None = None
    title: str | None = None


@dataclass
class PhotoAlbum:
    """A photo album (one gallery "folder" of the school)."""

    url: str
    album_id: str | None = None
    title: str | None = None
    date: date | None = None
    cover_url: str | None = None
    photo_count: int | None = None
    photos: list[Photo] = field(default_factory=list)


class Photos(Module):
    def _absolute(self, url: str) -> str:
        return urljoin(f"https://{self.edupage.subdomain}.edupage.org/", url)

    def _get_page(self, url: str) -> tuple[str, str]:
        response = self.edupage.session.get(url)

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        if "/login/" in response.url:
            raise ExpiredSessionException(
                "EduPage redirected the gallery request to the login page."
            )

        return response.text, response.url

    @ModuleHelper.logged_in
    def get_gallery_html(self, url: str | None = None) -> str:
        """Get the raw HTML of the gallery (or of one album) page.

        Args:
            url (Optional[str]): Absolute or relative URL. Defaults to
                ``/photos/``.

        Returns:
            str: The raw HTML document.
        """

        page_url = self._absolute(url or "/photos/")
        return self._get_page(page_url)[0]

    @ModuleHelper.logged_in
    def get_albums(self) -> list[PhotoAlbum]:
        """Get the list of photo albums visible to the logged-in account.

        Returns:
            list[PhotoAlbum]: Albums in the order EduPage lists them.
        """

        document, url = self._get_page(self._absolute("/photos/"))
        albums = self.parse_albums(document, url)

        if not albums:
            raise MissingDataException(
                "EduPage did not return any photo albums (the gallery may be "
                "empty or hidden for this account)."
            )

        return albums

    @ModuleHelper.logged_in
    def get_album_photos(self, album: PhotoAlbum | str) -> PhotoAlbum:
        """Get an album together with the photos visible in its markup.

        EduPage sometimes loads the photos of an album with JavaScript. When
        that happens the returned album has an empty :attr:`PhotoAlbum.photos`
        list; use :meth:`get_gallery_html` to inspect the raw page.

        Args:
            album (Union[PhotoAlbum, str]): An album from :meth:`get_albums`,
                an album URL, or a URL hash such as
                ``#photos:text/text37:140``.

        Returns:
            PhotoAlbum: The album with its photos filled in where available.
        """

        if isinstance(album, PhotoAlbum):
            album_url = album.url
            album_id = album.album_id
        else:
            album_url = album
            album_id = _album_id_from_url(album)

        if not album_url:
            raise MissingDataException("The album has no URL.")

        if album_url.startswith("#") or not album_url.startswith("http"):
            page_url = self._absolute("/photos/" + album_url)
        else:
            page_url = album_url

        document, final_url = self._get_page(page_url)
        tree = parse_html(document)

        scope = self._find_album_scope(tree, album_id)
        photos = self.parse_photos(scope or tree, final_url)

        if isinstance(album, PhotoAlbum):
            album.photos = photos
            return album

        parsed_album = next(
            (candidate for candidate in self.parse_albums(document, final_url)
             if album_id and candidate.album_id == album_id),
            None,
        )

        if parsed_album is None:
            parsed_album = PhotoAlbum(
                url=album_url, album_id=album_id, photos=photos
            )
        else:
            parsed_album.photos = photos

        return parsed_album

    @ModuleHelper.logged_in
    def download_photo(self, photo: Photo | str) -> bytes:
        """Download one photo.

        Args:
            photo (Union[Photo, str]): A :class:`Photo` or an image URL.

        Returns:
            bytes: The raw image data.
        """

        url = photo.url if isinstance(photo, Photo) else photo
        response = self.edupage.session.get(self._absolute(url))

        if response.status_code != 200:
            raise RequestError(
                f"Edupage returned an error: status={response.status_code}"
            )

        return response.content

    @ModuleHelper.logged_in
    def download_album(self, album: PhotoAlbum, directory: str | Path) -> list[Path]:
        """Download every photo of an album into ``directory``.

        Files are named ``0001.jpg``, ``0002.jpg``, ... by their position.

        Args:
            album (PhotoAlbum): The album to download.
            directory (Union[str, Path]): Destination directory.

        Returns:
            list[Path]: The written files.
        """

        if not album.photos:
            album = self.get_album_photos(album)

        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)

        written = []
        for index, photo in enumerate(album.photos, start=1):
            extension = Path(urlparse(photo.url).path).suffix or ".jpg"
            if extension.lower() not in _IMAGE_EXTENSIONS:
                extension = ".jpg"

            path = target / f"{index:04d}{extension}"
            path.write_bytes(self.download_photo(photo))
            written.append(path)

        return written

    # Parsing helpers

    @staticmethod
    def _find_album_scope(tree: Element, album_id: str | None) -> Element | None:
        if album_id is None:
            return None

        for element in tree.iter():
            for attribute in ("data-album", "data-albumid", "data-id", "id"):
                if element.get(attribute) == album_id:
                    return element

        for element in tree.iter():
            if any(str(album_id) in class_name for class_name in element.classes):
                return element

        return None

    @classmethod
    def parse_albums(cls, document: str, base_url: str = "") -> list[PhotoAlbum]:
        """Parse the album list out of a ``/photos/`` document."""

        tree = parse_html(document)
        albums: list[PhotoAlbum] = []
        seen: set[str] = set()

        def add(album: PhotoAlbum):
            key = album.url
            if not key or key in seen:
                return
            seen.add(key)
            albums.append(album)

        # Current gallery markup: <ul class="photos"> with .noticeboardItem
        for item in tree.find_all("li"):
            if not (item.has_class("noticeboardItem") or item.get("data-date")):
                continue

            link = item.find("a")
            href = link.get("href") if link is not None else None
            if not href:
                continue

            image = item.find("img")
            title_element = (
                item.find(class_name="textContent")
                or item.find(class_name="text")
                or item.find(class_name="descContent")
            )
            title = title_element.text() if title_element is not None else None

            add(
                PhotoAlbum(
                    url=urljoin(base_url, href) if href else base_url,
                    album_id=_album_id_from_url(href),
                    title=title or None,
                    date=_parse_date(item.get("data-date")),
                    cover_url=_image_url(image) if image is not None else None,
                )
            )

        # Older/alternate gallery list used by some schools.
        for link in tree.find_all("a"):
            href = link.get("href")
            if not href or not _ALBUM_HASH.search(href):
                continue

            image = link.find("img")
            add(
                PhotoAlbum(
                    url=urljoin(base_url, href),
                    album_id=_album_id_from_url(href),
                    title=link.get("title") or link.text() or None,
                    cover_url=_image_url(image) if image is not None else None,
                )
            )

        return albums

    @classmethod
    def parse_photos(cls, element: Element, base_url: str = "") -> list[Photo]:
        """Parse the photos inside an album element."""

        photos: list[Photo] = []
        seen: set[str] = set()

        def add(photo: Photo):
            key = photo.url
            if not key or key in seen:
                return
            seen.add(key)
            photos.append(photo)

        for thumb in element.find_all(class_name="photos-photoThumb"):
            image = thumb.find("img")
            link = thumb.find("a")

            url = None
            if image is not None:
                url = _image_url(image)
            if not url and link is not None:
                url = link.get("href")

            if not url:
                continue

            thumbnail_url = _image_url(image) if image is not None else None
            title = None
            if image is not None:
                title = image.get("title") or image.get("alt")
            title = title or thumb.get("data-title") or thumb.get("title")

            add(
                Photo(
                    url=urljoin(base_url, url),
                    photo_id=thumb.get("data-id") or thumb.get("data-photo-id"),
                    thumbnail_url=urljoin(base_url, thumbnail_url)
                    if thumbnail_url
                    else None,
                    title=title or None,
                )
            )

        if photos:
            return photos

        # Fallback: plain image links and images on the page.
        for image in element.find_all("img"):
            url = _image_url(image)
            if not url or not _looks_like_image(url):
                continue

            add(
                Photo(
                    url=urljoin(base_url, url),
                    thumbnail_url=urljoin(base_url, url),
                    title=image.get("title") or image.get("alt") or None,
                )
            )

        for link in element.find_all("a"):
            href = link.get("href")
            if not href or not _looks_like_image(href):
                continue

            add(
                Photo(
                    url=urljoin(base_url, href),
                    title=link.get("title") or link.text() or None,
                )
            )

        return photos