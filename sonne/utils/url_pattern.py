"""Expanding blog.url_pattern into a post's URL below the blog folder."""

import re
from datetime import datetime


class _DatePart(int):
    """A year, month or day for url_pattern: zero-padded as text, an int to format specs.

    "{month}" gives "05", as it always has; "{month:02d}" and "{month:d}"
    work too, where a plain string failed every post (B97).
    """

    width: int = 2

    def __new__(cls, value: int, width: int = 2):
        part = super().__new__(cls, value)
        part.width = width
        return part

    def __str__(self) -> str:
        return f"{int(self):0{self.width}d}"

    def __format__(self, spec: str) -> str:
        return str(self) if not spec else format(int(self), spec)


def expand_url_pattern(url_pattern: str, date: datetime, slug: str) -> str:
    """A post's URL below the blog folder, from blog.url_pattern.

    Raises:
        KeyError, IndexError, ValueError: For unknown placeholders or format
            specs, or a pattern whose result leaves the blog folder.
    """
    expanded = url_pattern.format(
        year=_DatePart(date.year, 4),
        month=_DatePart(date.month),
        day=_DatePart(date.day),
        slug=slug,
    )
    parts = [part for part in re.split(r"[/\\]+", expanded) if part]
    if not parts or any(part in (".", "..") for part in parts):
        raise ValueError(f"it gives {expanded!r}, which is not a path inside the blog folder")
    return "/".join(parts)
