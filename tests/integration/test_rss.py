"""RSS feed generation."""

import xml.etree.ElementTree as ET

import pytest


@pytest.fixture
def rss_out(site_factory, builder):
    site = site_factory("blog", overlay="blog_site")
    _, out = builder(site)
    feeds = list(out.rglob("feed.xml"))
    assert feeds, "no feed.xml generated anywhere in output"
    return feeds[0]


class TestRss:
    def test_feed_exists_and_looks_like_rss(self, rss_out):
        text = rss_out.read_text(encoding="utf-8")
        assert "<rss" in text
        assert "<item>" in text

    def test_feed_is_valid_xml_with_special_chars(self, rss_out):
        tree = ET.parse(rss_out)
        titles = [t.text for t in tree.getroot().iter("title")]
        assert "Tips & Tricks <fast>" in titles

    def test_pubdate_has_real_utc_offset(self, rss_out):
        from email.utils import parsedate_to_datetime

        tree = ET.parse(rss_out)
        # An empty <pubDate> becomes "", which parsedate_to_datetime rejects
        dates = [d.text or "" for d in tree.getroot().iter("pubDate")]
        assert dates
        for d in dates:
            parsed = parsedate_to_datetime(d)
            assert parsed.tzinfo is not None


def test_control_characters_do_not_break_the_feed(site_factory, builder):
    """B60: text pasted from elsewhere can carry characters XML 1.0 forbids."""
    site = site_factory("blog", overlay="blog_site")
    (site / "content" / "blog" / "2025-06-01-ctl.md").write_text(
        # YAML's own "\v" escape puts a vertical tab (U+000B) in the title.
        '---\ntitle: "Ctl\\v title"\ndate: 2025-06-01\n---\nBody\x0c with \x01 controls\n',
        encoding="utf-8",
    )
    _, out = builder(site)
    tree = ET.parse(next(out.rglob("feed.xml")))
    titles = [t.text for t in tree.getroot().iter("title")]
    assert "Ctl title" in titles


def test_feed_path_may_point_into_a_subdirectory(site_factory, builder):
    site = site_factory("blog", overlay="blog_site")
    _, out = builder(site, config_overrides={("blog", "rss", "path"): "feeds/blog.xml"})
    assert (out / "feeds" / "blog.xml").exists()


CONTENT_ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"

FULL_CONTENT_POST = """---
title: Feed Post
date: 2025-05-01
---

The whole body, not just an excerpt. See [the notes](notes/) and [home](/).

![A red square](red.png)
"""


class TestFullContent:
    @pytest.fixture
    def feed_site(self, site_factory, image_factory):
        site = site_factory("blog", overlay="blog_site")
        post_dir = site / "content" / "blog"
        (post_dir / "2025-05-01-feed-post.md").write_text(FULL_CONTENT_POST, encoding="utf-8")
        image_factory(post_dir / "red.png", size=(64, 64))
        return site

    @staticmethod
    def feed_item(out, title):
        tree = ET.parse(next(out.rglob("feed.xml")))
        return next(i for i in tree.getroot().iter("item") if i.findtext("title") == title)

    def test_item_carries_the_whole_post_with_absolute_urls(self, feed_site, builder):
        from bs4 import BeautifulSoup

        _, out = builder(feed_site, {("site", "base_url"): "https://example.com/"})
        body = self.feed_item(out, "Feed Post").findtext(CONTENT_ENCODED)
        assert body and "The whole body, not just an excerpt." in body
        soup = BeautifulSoup(body, "html.parser")
        post_dir = "https://example.com/blog/2025/05/01/feed-post/"
        hrefs = {a.get_text(): a.get("href") for a in soup.find_all("a")}
        assert hrefs["the notes"] == post_dir + "notes/"
        assert hrefs["home"] == "https://example.com/"
        sources = [str(img.get("src")) for img in soup.find_all("img")]
        assert sources and all(src.startswith(post_dir) for src in sources)
        assert soup.find("button") is None

    def test_full_content_false_keeps_excerpt_only(self, feed_site, builder):
        _, out = builder(feed_site, {("blog", "rss", "full_content"): False})
        item = self.feed_item(out, "Feed Post")
        assert item.find(CONTENT_ENCODED) is None
        assert item.findtext("description")
