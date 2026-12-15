"""B115: html.parser before 3.13 decoded "&center=" in attribute values to "¢er="."""

import pytest

from sonne.utils.html_parsing import parse_html, protect_attribute_ampersands


@pytest.mark.parametrize(
    "href",
    [
        "/map?zoom=1&center=2&region=3",
        "/shop?currency_code=EUR&section=a",
        "/a?x=1&copyright=2",
        "/a?x=1&amp;y=2",
        "/a?q=&#169;",
    ],
)
def test_attribute_values_read_as_browsers_do(href):
    from html import unescape

    link = parse_html(f'<a href="{href}">x</a>').a
    assert link is not None
    expected = href if "&amp;" not in href and "&#" not in href else unescape(href)
    assert link["href"] == expected


def test_a_legacy_entity_before_a_space_is_still_a_reference():
    link = parse_html('<a title="&copy 2025">x</a>').a
    assert link is not None
    assert link["title"] == "© 2025"


def test_text_between_tags_is_untouched():
    markup = "<p>&center= and &copy</p>"
    assert protect_attribute_ampersands(markup) == markup


def test_serialized_markup_keeps_the_ampersands():
    assert 'href="/m?a=1&amp;center=2"' in str(parse_html('<a href="/m?a=1&center=2">m</a>'))
