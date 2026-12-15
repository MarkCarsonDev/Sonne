"""Parsing HTML with BeautifulSoup without changing what attribute values say.

Python's html.parser before 3.13 decoded entity names without a semicolon
inside attribute values, where HTML does not: ``href="/map?x=1&center=2"``
came back as ``/map?x=1¢er=2``, and Sonne wrote that into pages and feeds
(B115). parse_html() escapes those ampersands first, so every Python reads
attribute values the way browsers do.
"""

import re
from html.entities import html5

from bs4 import BeautifulSoup

# Entity names browsers also accept without a semicolon ("&copy", "&amp").
_LEGACY_ENTITY_NAMES = frozenset(name for name in html5 if not name.endswith(";"))

_START_TAG = re.compile(
    r"""<[A-Za-z][^\s/>]*(?:\s+[^\s"'=<>/]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'=<>`]+))?)*\s*/?>"""
)
_ATTRIBUTE_VALUE = re.compile(r"""(=\s*)("[^"]*"|'[^']*'|[^\s"'=<>`]+)""")
_AMPERSAND = re.compile(r"&(?!#[0-9]+;|#[xX][0-9A-Fa-f]+;|[A-Za-z][A-Za-z0-9]*;)")
_NAME_AFTER = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def parse_html(markup: str) -> BeautifulSoup:
    """BeautifulSoup over markup, with html.parser, reading attributes as browsers do."""
    return BeautifulSoup(protect_attribute_ampersands(markup), "html.parser")


def protect_attribute_ampersands(markup: str) -> str:
    """Escape the ampersands in attribute values that browsers keep as plain "&".

    In an attribute, "&name" without a semicolon is a character reference
    only when name is a legacy entity and the next character is not "=" or
    alphanumeric (the HTML standard's rule); every other bare "&" is text.
    Text between tags is left alone: there browsers decode "&copy" too.
    """
    if "&" not in markup:
        return markup
    return _START_TAG.sub(lambda tag: _ATTRIBUTE_VALUE.sub(_protect_value, tag.group(0)), markup)


def _protect_value(match: "re.Match[str]") -> str:
    value = match.group(2)
    return match.group(1) + _AMPERSAND.sub(lambda amp: _escape_unless_reference(amp, value), value)


def _escape_unless_reference(amp: "re.Match[str]", value: str) -> str:
    name = _NAME_AFTER.match(value, amp.end())
    if name is not None and name.group(0) in _LEGACY_ENTITY_NAMES:
        following = value[name.end() : name.end() + 1]
        if following != "=":  # "&copy " is ©; "&copy=" and "&copyx" are text
            return "&"
    return "&amp;"
