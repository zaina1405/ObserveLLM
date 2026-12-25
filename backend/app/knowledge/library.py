"""Books: markdown files in data/books. '# Title' on the first line, pages
separated by '---'. Reading a book gives the reader one page at a time."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Book:
    slug: str
    title: str
    pages: tuple[str, ...]

    @property
    def gift_only(self) -> bool:
        return self.slug.startswith("gift_")


class Library:
    def __init__(self, books: dict[str, Book]):
        self.books = books

    @classmethod
    def load(cls, folder: Path) -> "Library":
        books: dict[str, Book] = {}
        for path in sorted(folder.glob("*.md")):
            text = path.read_text(encoding="utf-8").strip()
            lines = text.splitlines()
            title = lines[0].lstrip("# ").strip() if lines and lines[0].startswith("#") else path.stem
            body = "\n".join(lines[1:])
            pages = tuple(" ".join(p.split()) for p in body.split("---") if p.strip())
            books[path.stem] = Book(path.stem, title, pages)
        return cls(books)

    def find(self, query: str, include_gift_only: bool = True) -> Book | None:
        q = query.strip().lower()
        if not q:
            return None
        pool = [b for b in self.books.values() if include_gift_only or not b.gift_only]
        for b in pool:
            if q == b.title.lower() or q == b.slug:
                return b
        for b in pool:
            if q in b.title.lower() or b.title.lower() in q:
                return b
        return None

    def titles(self) -> list[str]:
        """Titles anyone can borrow from the Library Stone."""
        return [b.title for b in self.books.values() if not b.gift_only]

    def gift_books(self) -> list[Book]:
        """Books that only arrive as gifts from beyond the glass."""
        return [b for b in self.books.values() if b.gift_only]
