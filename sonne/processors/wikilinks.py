"""Wikilinks: Obsidian-style ``[[target|text]]`` links and ``![[image.jpg|alt]]`` embeds.

Enabled with ``content.wikilinks``. Links work in three steps:

1. :func:`convert_image_embeds` rewrites image embeds in the Markdown source
   to standard Markdown images, so the image pipelines treat them exactly
   like ``![alt](image.jpg)``.
2. :class:`WikiLinkExtension` turns every other ``[[...]]`` (and a page
   embed, ``![[note]]``) into an ``<a data-wikilink="target">`` placeholder.
   Being a Markdown inline pattern, it leaves code spans and blocks alone.
3. :func:`resolve_wikilinks` points the placeholders at their pages once
   every page and post URL is known (posts are converted before that).

Targets resolve like Obsidian's: by path under the content folder, or by
file name alone, ignoring case and a ``.md`` suffix.
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as etree
from pathlib import Path, PurePosixPath
from typing import Callable
from urllib.parse import quote

from markdown.extensions import Extension
from markdown.inlinepatterns import InlineProcessor

from sonne.utils.html_parsing import parse_html

logger = logging.getLogger("sonne")

PLACEHOLDER_ATTR = "data-wikilink"
MISSING_CLASS = "wikilink-missing"

# Raster and vector images Obsidian embeds; other embeds become links.
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".bmp", ".svg"}
MARKDOWN_SUFFIXES = {".md", ".markdown"}

IMAGE_EMBED = re.compile(r"!\[\[([^\]\n]+)\]\]")
# Code the embed rewrite must not touch: fenced blocks, then inline spans.
CODE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[ \t]*$|`[^`\n]+`", re.DOTALL | re.MULTILINE)
SIZE = re.compile(r"^(\d+)(?:x(\d+))?$")
WIKILINK = r"!?\[\[([^\]\n]+?)\]\]"
# Before Markdown's own links (160) and after code spans (190) and escapes (180).
WIKILINK_PRIORITY = 175


def convert_image_embeds(text: str, source_path: str, content_dir: str) -> str:
    """Rewrite ``![[image.ext|alt]]`` to ``![alt](path)`` outside code.

    The path is the target as written when that file exists beside the
    source; otherwise the one file of that name under content_dir, made
    relative to the source. A bare number after ``|`` is a width
    (``300``) or width and height (``300x200``), as in Obsidian.
    """
    source_dir = Path(source_path).parent

    def replace(match: re.Match) -> str:
        target, _, option = match.group(1).partition("|")
        target, option = target.strip(), option.strip()
        if PurePosixPath(target.split("#")[0]).suffix.lower() not in IMAGE_EXTENSIONS:
            return match.group(0)
        path = _image_path(target, source_dir, Path(content_dir), source_path)
        size = SIZE.match(option)
        alt = "" if size else option.replace("]", r"\]")
        image = f"![{alt}]({quote(path, safe='/#')})"
        if size:
            attrs = f'width="{size.group(1)}"'
            if size.group(2):
                attrs += f' height="{size.group(2)}"'
            image += f"{{: {attrs} }}"
        return image

    pieces, last = [], 0
    for code in CODE.finditer(text):
        pieces.append(IMAGE_EMBED.sub(replace, text[last : code.start()]))
        pieces.append(code.group(0))
        last = code.end()
    pieces.append(IMAGE_EMBED.sub(replace, text[last:]))
    return "".join(pieces)


def _image_path(target: str, source_dir: Path, content_dir: Path, source_path: str) -> str:
    if "://" in target or target.startswith("/") or (source_dir / target).exists():
        return target
    name = PurePosixPath(target).name.lower()
    matches = (
        sorted(p for p in content_dir.rglob("*") if p.is_file() and p.name.lower() == name)
        if content_dir.is_dir()
        else []
    )
    if not matches:
        logger.warning(f"{source_path}: embedded image not found: {target}")
        return target
    if len(matches) > 1:
        logger.warning(
            f"{source_path}: several images are named {PurePosixPath(target).name}; "
            f"using {matches[0]}"
        )
    return Path(os.path.relpath(matches[0], source_dir)).as_posix()


class _WikiLinkProcessor(InlineProcessor):
    def handleMatch(self, m, data):  # type: ignore[override]  # Markdown's untyped signature
        target, _, alias = m.group(1).partition("|")
        target, alias = target.strip(), alias.strip()
        el = etree.Element("a")
        el.set(PLACEHOLDER_ATTR, target)
        el.text = alias or _display_text(target)
        return el, m.start(0), m.end(0)


def _display_text(target: str) -> str:
    """Link text for ``[[target]]``: the target, or ``note > heading``."""
    page, _, heading = target.partition("#")
    heading = heading.lstrip("^")
    if not page:
        return heading
    return f"{page} > {heading}" if heading else page


class WikiLinkExtension(Extension):
    """Python-Markdown extension emitting wikilink placeholders."""

    def extendMarkdown(self, md):  # Markdown's API name
        md.inlinePatterns.register(
            _WikiLinkProcessor(WIKILINK, md), "sonne_wikilink", WIKILINK_PRIORITY
        )


class WikiLinkIndex:
    """Finds a page's URL from a wikilink target.

    Args:
        entries: (source path, URL) of every page and post.
        content_dir: The content folder the source paths are under.
    """

    def __init__(self, entries: list[tuple[str, str]], content_dir: str):
        self._by_path: dict[str, str] = {}
        self._by_name: dict[str, list[tuple[str, str]]] = {}
        for source, url in entries:
            rel = PurePosixPath(Path(os.path.relpath(source, content_dir)).as_posix())
            key = _key(rel)
            self._by_path.setdefault(key, url)
            self._by_name.setdefault(rel.stem.lower(), []).append((str(rel), url))
            if rel.stem.lower() == "index" and str(rel.parent) != ".":
                self._by_path.setdefault(str(rel.parent).lower(), url)
        for candidates in self._by_name.values():
            candidates.sort()

    def resolve(self, target: str, source: str) -> str | None:
        """The URL for target (a page part, without #heading), or None."""
        key = _key(PurePosixPath(target.strip().lstrip("/")))
        if key in self._by_path:
            return self._by_path[key]
        name = PurePosixPath(key).name
        candidates = [
            (rel, url)
            for rel, url in self._by_name.get(name, [])
            if _key(PurePosixPath(rel)) == key or _key(PurePosixPath(rel)).endswith("/" + key)
        ]
        if not candidates:
            return None
        if len(candidates) > 1:
            others = ", ".join(rel for rel, _ in candidates[1:])
            logger.warning(
                f"{source}: [[{target}]] matches several pages; using {candidates[0][0]} "
                f"(also: {others})"
            )
        return candidates[0][1]


def _key(rel: PurePosixPath) -> str:
    if rel.suffix.lower() in MARKDOWN_SUFFIXES:
        rel = rel.with_suffix("")
    return str(rel).lower()


def resolve_wikilinks(
    html: str, index: WikiLinkIndex, source: str, heading_slug: Callable[[str], str]
) -> str:
    """Point wikilink placeholders in html at their pages.

    A target that is no page becomes a ``<span class="wikilink-missing">``
    with the link text, and the build warns.
    """
    if PLACEHOLDER_ATTR not in html:
        return html
    soup = parse_html(html)
    for a in soup.find_all("a", attrs={PLACEHOLDER_ATTR: True}):
        target = str(a[PLACEHOLDER_ATTR])
        del a[PLACEHOLDER_ATTR]
        page, _, heading = target.partition("#")
        fragment = f"#{heading_slug(heading.lstrip('^'))}" if heading else ""
        url = index.resolve(page, source) if page else ""
        if url is None:
            logger.warning(f"{source}: wikilink target not found: [[{target}]]")
            a.name = "span"
            a["class"] = MISSING_CLASS
            continue
        a["href"] = url + fragment
    return str(soup)
