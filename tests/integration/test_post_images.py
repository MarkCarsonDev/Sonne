"""Post image bugs found by the max review (B91-B94)."""

import xml.etree.ElementTree as ET

from bs4 import BeautifulSoup, Tag

CONTENT_ENCODED = "{http://purl.org/rss/1.0/modules/content/}encoded"


def _post(site, name, front_matter, body):
    path = site / "content" / "blog" / name
    path.write_text(f"---\n{front_matter}---\n{body}\n", encoding="utf-8")
    return path


def _soup(path):
    return BeautifulSoup(path.read_text("utf-8"), "html.parser")


def _attr(tag, name: str) -> str:
    """A tag's attribute as text; fails the test when the tag or attribute is missing."""
    assert isinstance(tag, Tag), tag
    value = tag.get(name)
    assert isinstance(value, str), (name, value)
    return value


def test_same_day_posts_keep_their_own_images_in_html_style(site_factory, builder, image_factory):
    """B91: html-style posts of one day shared a folder; photo.jpg overwrote photo.jpg."""
    site = site_factory("blog")
    for name, color in (("red", (255, 0, 0)), ("blue", (0, 0, 255))):
        folder = site / "content" / "blog" / name
        folder.mkdir()
        image_factory(folder / "photo.png", size=(32, 32), color=color)
        _post(site, f"{name}/{name}.md", f"title: {name}\ndate: 2025-05-05\n", "![p](photo.png)")
    _, out = builder(site, {"url_style": "html", ("images", "dither"): False})
    from PIL import Image

    for name, color in (("red", (255, 0, 0)), ("blue", (0, 0, 255))):
        page = out / "blog" / "2025" / "05" / "05" / f"{name}.html"
        src = _attr(_soup(page).find("img"), "src")
        assert src.startswith("/blog/2025/05/05/")
        with Image.open(out / src.lstrip("/")) as img:
            assert img.convert("RGB").getpixel((0, 0)) == color


def test_post_images_are_linked_from_the_site_root(site_factory, builder, image_factory):
    """B91: relative image URLs broke on hosts serving /slug without a redirect."""
    site = site_factory("blog")
    image_factory(site / "content" / "blog" / "pic.png")
    _post(site, "p.md", "title: P\ndate: 2025-01-01\n", "![x](pic.png)")
    _, out = builder(site)
    img = _soup(next(out.rglob("p/index.html"))).find("img")
    assert _attr(img, "src") == "/blog/2025/01/01/p/pic.png"  # the blog starter does not dither
    assert (out / _attr(img, "src").lstrip("/")).exists()
    _, out = builder(site, {("images", "dither"): True})
    img = _soup(next(out.rglob("p/index.html"))).find("img")
    assert _attr(img, "src") == "/blog/2025/01/01/p/dithered/pic.png"
    assert _attr(img, "data-original-src") == "/blog/2025/01/01/p/pic.png"
    assert (out / _attr(img, "src").lstrip("/")).exists()


def test_covers_have_root_relative_urls_for_listings(site_factory, builder, image_factory):
    """B92: the blog index showed covers at /blog/cover.png (404)."""
    site = site_factory("blog")
    image_factory(site / "content" / "blog" / "cover.png")
    _post(site, "c.md", "title: C\ndate: 2025-01-01\ncover_img: cover.png\n", "Body")
    _, out = builder(site)
    sources = [_attr(img, "src") for img in _soup(out / "blog" / "index.html").find_all("img")]
    assert sources and all((out / src.lstrip("/")).exists() for src in sources)


def test_reference_style_and_jinja_images_are_published(site_factory, builder, image_factory):
    """B93: only inline ![..](..) and <img> in the raw Markdown were found."""
    site = site_factory("blog")
    folder = site / "content" / "blog"
    image_factory(folder / "boat.png")
    image_factory(folder / "a.png")
    _post(
        site,
        "r.md",
        "title: R\ndate: 2025-01-01\njinja: true\nphotos: [a.png]\n",
        "![A boat][boat]\n\n{% for p in page.metadata.photos %}![x]({{ p }}){% endfor %}\n\n"
        "[boat]: boat.png",
    )
    _, out = builder(site)
    folder_out = out / "blog" / "2025" / "01" / "01" / "r"
    assert (folder_out / "boat.png").exists()
    assert (folder_out / "a.png").exists()


def test_percent_encoded_image_names_are_found(site_factory, builder, image_factory):
    """B94: ![x](my%20pic.png) looked for a file named "my%20pic.png"."""
    site = site_factory("blog")
    image_factory(site / "content" / "blog" / "my pic.png")
    _post(site, "s.md", "title: S\ndate: 2025-01-01\n", "![x](my%20pic.png)")
    _, out = builder(site)
    folder_out = out / "blog" / "2025" / "01" / "01" / "s"
    assert (folder_out / "my pic.png").exists()
    img = _soup(folder_out / "index.html").find("img")
    assert _attr(img, "src") == "/blog/2025/01/01/s/my%20pic.png"


def test_feed_anchor_links_stay_on_the_html_style_post(site_factory, builder):
    """B91: in html style "#note" resolved to the day folder, not the post."""
    site = site_factory("blog")
    _post(site, "n.md", "title: N\ndate: 2025-01-01\n", "See [the note](#note).")
    _, out = builder(site, {"url_style": "html", ("site", "base_url"): "https://example.com"})
    items = ET.parse(out / "feed.xml").getroot().iter("item")
    body = next(i for i in items if i.findtext("title") == "N").findtext(CONTENT_ENCODED)
    href = _attr(BeautifulSoup(str(body), "html.parser").find("a"), "href")
    assert href == "https://example.com/blog/2025/01/01/n.html#note"
