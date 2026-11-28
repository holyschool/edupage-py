"""A tiny, dependency-free HTML tree.

EduPage renders most modules as plain HTML documents. This module builds just
enough of a tree on top of :mod:`html.parser` to let the scraping modules find
elements by tag, id, class or attribute without pulling in BeautifulSoup.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Iterator

_VOID_ELEMENTS = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "param",
    "source",
    "track",
    "wbr",
}

# Elements whose text never belongs to the visible content.
_INVISIBLE_ELEMENTS = {"script", "style", "noscript", "template"}

_WHITESPACE = re.compile(r"\s+")


class Element:
    """A minimal HTML element node.

    Text nodes are stored as plain ``str`` items in :attr:`children`.
    """

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(
        self, tag: str, attrs: list[tuple[str, str]] | None = None, parent=None
    ):
        self.tag = tag.lower()
        self.attrs: dict[str, str] = {
            name.lower(): (value if value is not None else "")
            for name, value in (attrs or [])
        }
        self.children: list[Element | str] = []
        self.parent = parent

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Element {self.tag!r} attrs={self.attrs!r}>"

    def get(self, name: str, default: str | None = None) -> str | None:
        return self.attrs.get(name.lower(), default)

    @property
    def classes(self) -> list[str]:
        return self.attrs.get("class", "").split()

    def has_class(self, name: str) -> bool:
        return name in self.classes

    def _matches(
        self,
        tag=None,
        class_name: str | None = None,
        id: str | None = None,
        **attrs,
    ) -> bool:
        if tag is not None:
            if isinstance(tag, (set, frozenset, tuple, list)):
                if self.tag not in tag:
                    return False
            elif self.tag != tag:
                return False

        if id is not None and self.attrs.get("id") != id:
            return False

        if class_name is not None:
            class_names = class_name.split() if isinstance(class_name, str) else class_name
            for name in class_names:
                if not self.has_class(name):
                    return False

        for name, value in attrs.items():
            if self.attrs.get(name) != value:
                return False

        return True

    def iter(
        self,
        tag=None,
        class_name: str | None = None,
        id: str | None = None,
        **attrs,
    ) -> Iterator[Element]:
        """Yield descendants matching the filter (depth-first)."""

        for child in self.children:
            if not isinstance(child, Element):
                continue

            if child._matches(tag, class_name, id, **attrs):
                yield child

            yield from child.iter(tag, class_name, id, **attrs)

    def find(
        self,
        tag=None,
        class_name: str | None = None,
        id: str | None = None,
        **attrs,
    ) -> Element | None:
        return next(self.iter(tag, class_name, id, **attrs), None)

    def find_all(
        self,
        tag=None,
        class_name: str | None = None,
        id: str | None = None,
        **attrs,
    ) -> list[Element]:
        return list(self.iter(tag, class_name, id, **attrs))

    def text(self, separator: str = " ") -> str:
        """Return the visible text of this element and its descendants."""

        parts: list[str] = []

        def walk(element: Element):
            for child in element.children:
                if isinstance(child, Element):
                    if child.tag in _INVISIBLE_ELEMENTS:
                        continue
                    walk(child)
                    # Keep inline elements from gluing words together.
                    parts.append(separator)
                else:
                    parts.append(child)

        walk(self)
        return _WHITESPACE.sub(" ", "".join(parts)).strip()

    def strip_text(self) -> str:
        """Return the text without any whitespace inside it."""

        return _WHITESPACE.sub("", self.text())


class _TreeBuilder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("#document")
        self._stack: list[Element] = [self.root]

    def handle_starttag(self, tag: str, attrs):
        element = Element(tag, attrs, self._stack[-1])
        self._stack[-1].children.append(element)

        if element.tag not in _VOID_ELEMENTS:
            self._stack.append(element)

    def handle_startendtag(self, tag: str, attrs):
        element = Element(tag, attrs, self._stack[-1])
        self._stack[-1].children.append(element)

    def handle_endtag(self, tag: str):
        tag = tag.lower()

        # Close the nearest matching element. Browsers tolerate stray or
        # unbalanced tags, and so must we.
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str):
        if data:
            self._stack[-1].children.append(data)


def parse_html(document: str) -> Element:
    """Parse an HTML document into an :class:`Element` tree."""

    builder = _TreeBuilder()
    builder.feed(document or "")
    builder.close()
    return builder.root