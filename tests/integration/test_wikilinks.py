"""Wikilinks: `[[target|text]]` links and `![[image.jpg|alt]]` embeds (content.wikilinks).

Obsidian-style links resolve to the URL of the page or post they name, by
path under content/ or by file name alone, ignoring case. They are off by
default, so `[[` in existing sites keeps meaning what it always meant.
"""

import logging

from bs4 import BeautifulSoup

WIKILINKS_ON = {("content", "wikilinks"): True, "url_style": "clean"}
WELCOME_URL = "/blog/2025/01/01/welcome-to-sonne"


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _links_page(site, body):
    _write(site / "content" / "links.md", f"---\ntitle: Links\n---\n\n{body}\n")


def _main(out, rel):
    soup = BeautifulSoup((out / rel).read_text("utf-8"), "html.parser")
    return soup.find("main") or soup


def _anchors(out, rel):
    return [(a.get("href"), a.get_text()) for a in _main(out, rel).find_all("a")]


def test_off_by_default(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "See [[about]].")
    _, out = builder(site, skip_images=True)
    assert "[[about]]" in _main(out, "links/index.html").get_text()


def test_page_link_uses_the_file_name_as_text(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "See [[about]].")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    assert ("/about", "about") in _anchors(out, "links/index.html")


def test_alias_sets_the_link_text(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "See [[about|who we are]].")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    assert ("/about", "who we are") in _anchors(out, "links/index.html")


def test_link_follows_url_style(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "See [[about]].")
    _, out = builder(site, {**WIKILINKS_ON, "url_style": "html"}, skip_images=True)
    assert ("/about.html", "about") in _anchors(out, "links.html")


def test_page_links_to_post_by_file_name(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "Read [[2025-01-01-welcome-to-sonne|the welcome post]].")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    assert (WELCOME_URL, "the welcome post") in _anchors(out, "links/index.html")


def test_post_links_to_page_and_post(site_factory, builder):
    site = site_factory("blog")
    post = site / "content" / "blog" / "2025-01-02-markdown-guide.md"
    post.write_text(
        post.read_text("utf-8") + "\n\nSee [[About]] and [[2025-01-01-welcome-to-sonne]].\n",
        encoding="utf-8",
    )
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    anchors = _anchors(out, "blog/2025/01/02/markdown-guide-for-blogging/index.html")
    assert ("/about", "About") in anchors
    assert (WELCOME_URL, "2025-01-01-welcome-to-sonne") in anchors


def test_feed_has_resolved_links(site_factory, builder):
    site = site_factory("blog")
    post = site / "content" / "blog" / "2025-01-02-markdown-guide.md"
    post.write_text(post.read_text("utf-8") + "\n\nSee [[about]].\n", encoding="utf-8")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    feed = (out / "feed.xml").read_text("utf-8")
    assert "http://localhost/about" in feed
    assert "data-wikilink" not in feed


def test_path_target_and_case(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "See [[Projects/Project-1]] and [[projects/project-2.md|two]].")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    anchors = _anchors(out, "links/index.html")
    assert ("/projects/project-1", "Projects/Project-1") in anchors
    assert ("/projects/project-2", "two") in anchors


def test_heading_fragment_matches_heading_id(site_factory, builder):
    site = site_factory("blog")
    _write(site / "content" / "about.md", "---\ntitle: About\n---\n\n## Our Story\n\nText.\n")
    _links_page(site, "See [[about#Our Story|the story]] and [[#Below]].\n\n## Below\n")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    assert _main(out, "about/index.html").find(id="our-story") is not None
    anchors = _anchors(out, "links/index.html")
    assert ("/about#our-story", "the story") in anchors
    assert ("#below", "Below") in anchors


def test_missing_target_warns_and_keeps_text(site_factory, builder, caplog):
    site = site_factory("blog")
    _links_page(site, "See [[nowhere|the void]].")
    with caplog.at_level(logging.WARNING, logger="sonne"):
        _, out = builder(site, WIKILINKS_ON, skip_images=True)
    main = _main(out, "links/index.html")
    assert "the void" in main.get_text()
    assert all(text != "the void" for _, text in _anchors(out, "links/index.html"))
    assert any("nowhere" in r.getMessage() and "links.md" in r.getMessage() for r in caplog.records)


def test_ambiguous_name_warns_and_picks_first_path(site_factory, builder, caplog):
    site = site_factory("blog")
    _write(site / "content" / "a" / "notes.md", "---\ntitle: A\n---\n\nA\n")
    _write(site / "content" / "b" / "notes.md", "---\ntitle: B\n---\n\nB\n")
    _links_page(site, "See [[notes]].")
    with caplog.at_level(logging.WARNING, logger="sonne"):
        _, out = builder(site, WIKILINKS_ON, skip_images=True)
    assert ("/a/notes", "notes") in _anchors(out, "links/index.html")
    assert any(
        "notes" in r.getMessage() and "b/notes.md" in r.getMessage().replace("\\", "/")
        for r in caplog.records
    )


def test_code_is_left_alone(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "Write `[[about]]` or:\n\n```\n![[photo.jpg|alt]]\n[[about]]\n```\n")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    main = _main(out, "links/index.html")
    assert main.find("a", href="/about") is None
    code, pre = main.find("code"), main.find("pre")
    assert code is not None and pre is not None
    assert "[[about]]" in code.get_text()
    assert "![[photo.jpg|alt]]" in pre.get_text()


def test_page_embed_becomes_a_link(site_factory, builder):
    site = site_factory("blog")
    _links_page(site, "![[about]]")
    _, out = builder(site, WIKILINKS_ON, skip_images=True)
    assert ("/about", "about") in _anchors(out, "links/index.html")


def test_image_embed_in_post(site_factory, builder, image_factory):
    site = site_factory("blog")
    post_dir = site / "content" / "blog"
    image_factory(post_dir / "photo.jpg")
    _write(
        post_dir / "2025-02-01-pics.md",
        "---\ntitle: Pics\ndate: 2025-02-01\n---\n\n![[photo.jpg|A red square]]\n",
    )
    _, out = builder(site, {**WIKILINKS_ON, ("images", "dither"): False})
    img = _main(out, "blog/2025/02/01/pics/index.html").find("img")
    assert img is not None
    assert img.get("alt") == "A red square"
    src = img.get("src")
    assert isinstance(src, str)
    assert (out / src.lstrip("/")).is_file()


def test_image_embed_found_by_name_elsewhere(site_factory, builder, image_factory):
    site = site_factory("blog")
    image_factory(site / "content" / "attachments" / "photo.jpg")
    _write(
        site / "content" / "blog" / "2025-02-01-pics.md",
        "---\ntitle: Pics\ndate: 2025-02-01\n---\n\n![[photo.jpg|A red square]]\n",
    )
    _, out = builder(site, {**WIKILINKS_ON, ("images", "dither"): False})
    img = _main(out, "blog/2025/02/01/pics/index.html").find("img")
    assert img is not None
    src = img.get("src")
    assert isinstance(src, str)
    assert (out / src.lstrip("/")).is_file()


def test_image_embed_width(site_factory, builder, image_factory):
    site = site_factory("blog")
    post_dir = site / "content" / "blog"
    image_factory(post_dir / "photo.jpg")
    _write(
        post_dir / "2025-02-01-pics.md",
        "---\ntitle: Pics\ndate: 2025-02-01\n---\n\n![[photo.jpg|300]]\n",
    )
    _, out = builder(site, {**WIKILINKS_ON, ("images", "dither"): False})
    img = _main(out, "blog/2025/02/01/pics/index.html").find("img")
    assert img is not None
    assert img.get("width") == "300"
