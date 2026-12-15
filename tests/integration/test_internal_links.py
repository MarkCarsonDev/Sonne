"""B105/B106: every internal link in a starter site leads to a file the build wrote.

Starters linked to /about/ in every URL style, to /feed.xml wherever the feed
was, and to blog pages that were only written when there were posts.
"""

from urllib.parse import unquote, urlsplit

import pytest
from bs4 import BeautifulSoup

STARTERS = ["minimal", "blog", "portfolio", "solar"]


def _broken_links(out):
    broken = set()
    for page in out.rglob("*.html"):
        soup = BeautifulSoup(page.read_text("utf-8"), "html.parser")
        for tag in soup.find_all(["a", "link"]):
            href = tag.get("href")
            if not isinstance(href, str):
                continue
            parts = urlsplit(href)
            if parts.scheme or parts.netloc or not parts.path.startswith("/"):
                continue
            target = out / unquote(parts.path).lstrip("/")
            found = (
                (target / "index.html").is_file()
                if parts.path.endswith("/")
                else target.is_file() or (target / "index.html").is_file()
            )
            if not found:
                broken.add((page.relative_to(out).as_posix(), href))
    return sorted(broken)


@pytest.mark.parametrize("url_style", ["clean", "directory", "html"])
@pytest.mark.parametrize("starter", STARTERS)
def test_starter_links_resolve(site_factory, builder, starter, url_style):
    site = site_factory(starter)
    _, out = builder(site, {"url_style": url_style}, skip_images=True)
    assert _broken_links(out) == []


@pytest.mark.parametrize("starter", ["blog", "portfolio", "solar"])
def test_links_resolve_without_posts(site_factory, builder, starter):
    site = site_factory(starter)
    for post in (site / "content" / "blog").rglob("*.md"):
        post.unlink()
    _, out = builder(site, skip_images=True)
    assert _broken_links(out) == []


def test_feed_link_follows_the_feed(site_factory, builder):
    site = site_factory("blog")
    _, out = builder(site, {("blog", "rss", "path"): "rss.xml"}, skip_images=True)
    assert 'href="/rss.xml"' in (out / "index.html").read_text("utf-8")
    _, out = builder(site, {("blog", "rss"): False}, skip_images=True)
    assert "application/rss+xml" not in (out / "index.html").read_text("utf-8")
