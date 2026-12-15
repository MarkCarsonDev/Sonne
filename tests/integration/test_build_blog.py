"""Full builds of the blog fixture site (bundled blog template + overlay posts)."""

import logging
import re

import pytest


@pytest.fixture
def blog_build(site_factory, builder):
    site = site_factory("blog", overlay="blog_site")
    generator, out = builder(site)
    return site, generator, out


class TestBlogBuild:
    def test_post_rendered_at_dated_url(self, blog_build, builder):
        _, _, out = blog_build
        post = out / "blog" / "2025" / "02" / "01" / "hello-world" / "index.html"
        assert post.exists()
        assert "Hello World" in post.read_text(encoding="utf-8")

    def test_blog_index_lists_posts(self, blog_build, builder):
        _, _, out = blog_build
        index = out / "blog" / "index.html"
        assert index.exists()
        assert "Hello World" in index.read_text(encoding="utf-8")

    def test_draft_directory_not_published(self, blog_build, builder):
        _, _, out = blog_build
        assert not any("secret" in p.name for p in out.rglob("*"))

    def test_tag_page_generated(self, blog_build, builder):
        _, _, out = blog_build
        assert any(p.is_dir() and p.name == "alpha" for p in out.rglob("alpha"))

    def test_regular_pages_still_render(self, blog_build, builder):
        _, _, out = blog_build
        assert (out / "about" / "index.html").exists()


class TestBlogKnownBugs:
    def test_filename_date_prefix_stripped_from_slug(self, blog_build, builder):
        _, _, out = blog_build
        assert (out / "blog" / "2025" / "03" / "05" / "shiny-day" / "index.html").exists()

    def test_post_with_drafts_substring_in_name_is_published(self, blog_build, builder):
        _, _, out = blog_build
        assert (out / "blog" / "2025" / "04" / "01" / "year-end-drafts" / "index.html").exists()

    def test_sibling_dir_starting_with_blog_name_is_rendered(self, blog_build, builder):
        _, _, out = blog_build
        assert (out / "blog-archive" / "note" / "index.html").exists()

    def test_bad_url_pattern_names_the_placeholder(self, site_factory, caplog, builder):
        site = site_factory("blog", overlay="blog_site")
        with caplog.at_level(logging.ERROR, logger="sonne"):
            builder(site, config_overrides={("blog", "url_pattern"): "{year}/{slugg}"})
        assert any("placeholder" in r.message and "slugg" in r.message for r in caplog.records)


class TestTaxonomyAndArchivePages:
    def test_category_page_lists_its_posts(self, blog_build):
        _, _, out = blog_build
        html = (out / "blog" / "categories" / "general" / "index.html").read_text(encoding="utf-8")
        assert "general" in html and "Hello World" in html

    def test_tag_page_lists_its_posts(self, blog_build):
        _, _, out = blog_build
        html = (out / "blog" / "tags" / "alpha" / "index.html").read_text(encoding="utf-8")
        assert "Posts Tagged: alpha" in html and "Hello World" in html

    def test_post_tag_links_use_canonical_slug(self, blog_build):
        _, _, out = blog_build
        post = out / "blog" / "2025" / "02" / "02" / "tips-tricks-fast" / "index.html"
        assert 'href="/blog/tags/qa-night/"' in post.read_text(encoding="utf-8")

    def test_date_archive_lists_its_posts(self, blog_build):
        _, _, out = blog_build
        html = (out / "blog" / "2025" / "02" / "index.html").read_text(encoding="utf-8")
        assert "February 2025" in html and "Hello World" in html


CODE_SAMPLE_POST = """---
title: Code Sample
date: 2025-05-01
---

Real image: ![Red](red.png)

```markdown
![Example](not-a-real-file.png)
```

Inline too: `![x](also-missing.png)`
"""


class TestPostImagesInCode:
    @pytest.fixture
    def code_sample_build(self, site_factory, builder, image_factory, caplog):
        site = site_factory("blog", overlay="blog_site")
        post_dir = site / "content" / "blog"
        (post_dir / "2025-05-01-code-sample.md").write_text(CODE_SAMPLE_POST, encoding="utf-8")
        image_factory(post_dir / "red.png")
        with caplog.at_level(logging.WARNING, logger="sonne"):
            _, out = builder(site)
        return out, [record.getMessage() for record in caplog.records]

    def test_real_image_is_published(self, code_sample_build):
        out, _ = code_sample_build
        assert (out / "blog" / "2025" / "05" / "01" / "code-sample" / "red.png").exists()

    def test_image_syntax_in_code_is_ignored(self, code_sample_build):
        _, messages = code_sample_build
        assert not any("Image not found" in message for message in messages)


def test_build_report_counts_rendered_posts(blog_build):
    _, generator, _ = blog_build
    assert generator.stats.blog_posts_processed == len(generator.blog_processor.posts) > 0


def write_post(site, name, front_matter, body="Body text.\n"):
    """Write a post into the site's blog directory (or a subdirectory of it)."""
    path = site / "content" / "blog" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{front_matter.strip()}\n---\n\n{body}", encoding="utf-8")
    return path


def feed_thumbnail_urls(out):
    return re.findall(r'<media:thumbnail url="([^"]+)"', (out / "feed.xml").read_text("utf-8"))


class TestPostDates:
    def test_timezone_aware_and_plain_dates_build_together(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        write_post(site, "zoned.md", "title: Zoned\ndate: 2024-01-05 12:00:00+02:00")

        _, out = builder(site)

        assert (out / "blog" / "2024" / "01" / "05" / "zoned" / "index.html").exists()
        assert "+0200</pubDate>" in (out / "feed.xml").read_text(encoding="utf-8")


class TestTaxonomyTerms:
    def test_case_variant_tags_share_one_page(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        write_post(site, "upper.md", "title: Upper Post\ndate: 2025-06-01\ntags: [Python]")
        write_post(site, "lower.md", "title: Lower Post\ndate: 2025-06-02\ntags: [python]")

        generator, out = builder(site)

        html = (out / "blog" / "tags" / "python" / "index.html").read_text(encoding="utf-8")
        assert "Upper Post" in html and "Lower Post" in html
        # One entry, named with the newest post's spelling.
        tags = generator.blog_processor.taxonomies["tags"]
        assert [name for name in tags if name.lower() == "python"] == ["python"]

    def test_post_listing_both_spellings_is_listed_once(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        write_post(site, "both.md", "title: Both\ndate: 2025-06-01\ntags: [Python, python]")

        generator, _ = builder(site)

        assert len(generator.blog_processor.taxonomies["tags"]["Python"]["posts"]) == 1


class TestFeedUrls:
    @pytest.fixture
    def cover_site(self, site_factory, image_factory):
        site = site_factory("blog", overlay="blog_site")
        write_post(site, "covered.md", "title: Covered\ndate: 2025-06-03\ncover_img: images/c.png")
        image_factory(site / "content" / "blog" / "images" / "c.png")
        return site

    @pytest.mark.parametrize("url_style", ["clean", "directory", "html"])
    def test_feed_thumbnail_points_at_published_cover(self, cover_site, builder, url_style):
        _, out = builder(cover_site, {"url_style": url_style})

        [thumbnail] = feed_thumbnail_urls(out)
        assert (out / thumbnail.removeprefix("http://localhost/")).exists()

    def test_trailing_slash_base_url_gives_single_slashes(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")

        _, out = builder(site, {("site", "base_url"): "https://example.com/"})

        feed = (out / "feed.xml").read_text(encoding="utf-8")
        assert "https://example.com/blog/" in feed
        assert "example.com//" not in feed


class TestDraftsAndPaths:
    def test_site_inside_a_drafts_folder_publishes_posts(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site", name="_drafts/site")

        _, out = builder(site)

        assert (out / "blog" / "2025" / "02" / "01" / "hello-world" / "index.html").exists()

    def test_post_image_cannot_escape_output_dir(
        self, site_factory, builder, image_factory, tmp_path
    ):
        site = site_factory("blog", overlay="blog_site")
        # Source resolves (from content/blog/a/b/c/d/e/) to tmp_path/escape.png; the same
        # ref from the post's output dir (output/blog/2025/06/04/deep/) lands above tmp_path.
        ref = "../" * 8 + "b36_escape.png"
        write_post(site, "a/b/c/d/e/deep.md", "title: Deep\ndate: 2025-06-04", f"![x]({ref})\n")
        image_factory(tmp_path / "b36_escape.png")
        escaped = tmp_path.parent / "b36_escape.png"

        try:
            builder(site)
            assert not escaped.exists()
        finally:
            escaped.unlink(missing_ok=True)


class TestDitherFailure:
    def test_failed_dither_links_the_original(
        self, site_factory, builder, image_factory, monkeypatch
    ):
        from sonne.processors.image_processor import ImageProcessor

        def broken_dither(self, image):
            raise RuntimeError("dither failed")

        monkeypatch.setattr(ImageProcessor, "dither", broken_dither)
        site = site_factory("blog", overlay="blog_site")
        write_post(site, "photo.md", "title: Photo\ndate: 2025-06-05", "![Red](red.jpg)\n")
        image_factory(site / "content" / "blog" / "red.jpg", fmt="JPEG")

        _, out = builder(site, {("images", "dither"): True})

        post_dir = out / "blog" / "2025" / "06" / "05" / "photo"
        assert not (post_dir / "dithered" / "red.png").exists()
        assert 'src="red.jpg"' in (post_dir / "index.html").read_text(encoding="utf-8")


class TestNonLocalImagesInPosts:
    @pytest.fixture
    def mixed_image_build(self, site_factory, builder, caplog):
        site = site_factory("blog", overlay="blog_site")
        body = '![Dot](data:image/png;base64,iVBORw0KGgo=)\n\n<img src="Logo.SVG" alt="Logo">\n'
        write_post(site, "mixed.md", "title: Mixed\ndate: 2025-06-06", body)
        with caplog.at_level(logging.WARNING, logger="sonne"):
            _, out = builder(site, {("images", "dither"): True})
        html = (out / "blog" / "2025" / "06" / "06" / "mixed" / "index.html").read_text("utf-8")
        return html, [record.getMessage() for record in caplog.records]

    def test_no_missing_image_warnings(self, mixed_image_build):
        _, messages = mixed_image_build

        assert not any("not found" in message for message in messages)

    def test_markup_keeps_their_sources(self, mixed_image_build):
        html, _ = mixed_image_build

        assert 'src="Logo.SVG"' in html
        assert "dithered/Logo.png" not in html


def test_image_referenced_twice_is_processed_once(
    site_factory, builder, image_factory, monkeypatch
):
    from sonne.processors.blog_processor import BlogProcessor

    dithered_sources = []
    original_save_dithered = BlogProcessor._save_dithered

    def counting_save_dithered(self, source_path, *args):
        dithered_sources.append(source_path)
        return original_save_dithered(self, source_path, *args)

    monkeypatch.setattr(BlogProcessor, "_save_dithered", counting_save_dithered)
    site = site_factory("blog", overlay="blog_site")
    write_post(
        site, "twice.md", "title: Twice\ndate: 2025-06-07", "![a](red.png)\n\n![b](red.png)\n"
    )
    image_factory(site / "content" / "blog" / "red.png")

    builder(site, {("images", "dither"): True})

    assert [path for path in dithered_sources if path.endswith("red.png")] == [
        str(site / "content" / "blog" / "red.png")
    ]


class TestBlogConfigShapes:
    def test_rss_false_writes_no_feed(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")

        _, out = builder(site, {("blog", "rss"): False})

        assert not (out / "feed.xml").exists()

    def test_empty_blog_directory_means_the_default(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")

        _, out = builder(site, {("blog", "directory"): ""})

        assert (out / "blog" / "2025" / "02" / "01" / "hello-world" / "index.html").exists()
        assert (out / "about" / "index.html").exists()
        assert not (out / "2025").exists()


class TestGeneratedPageTemplates:
    """Listing pages use the template configured for them (or the default name)."""

    @pytest.mark.parametrize(
        "config_keys, output_page",
        [
            (("blog", "list_template"), "blog/index.html"),
            (("blog", "taxonomies", "tags", "template"), "blog/tags/alpha/index.html"),
            (("blog", "taxonomies", "tags", "list_template"), "blog/tags/index.html"),
            (
                ("blog", "taxonomies", "categories", "template"),
                "blog/categories/general/index.html",
            ),
            (("blog", "taxonomies", "categories", "list_template"), "blog/categories/index.html"),
            (("blog", "archive_template"), "blog/2025/index.html"),
        ],
    )
    def test_configured_template_is_used(self, site_factory, builder, config_keys, output_page):
        site = site_factory("blog", overlay="blog_site")
        (site / "templates" / "custom_listing.html").write_text(
            "CUSTOM-LISTING {{ page.title }}", encoding="utf-8"
        )

        _, out = builder(site, {config_keys: "custom_listing.html"})

        assert "CUSTOM-LISTING" in (out / output_page).read_text(encoding="utf-8")

    def test_generated_page_gets_its_page_data_unchanged(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        (site / "templates" / "tag.html").write_text(
            "TAG={{ page.tag }} SLUG={{ page.tag_slug }} URL={{ page.url }}", encoding="utf-8"
        )

        generator, out = builder(site)

        html = (out / "blog" / "tags" / "alpha" / "index.html").read_text(encoding="utf-8")
        expected_url = generator.config.format_url("/blog/tags/alpha")
        assert f"TAG=alpha SLUG=alpha URL={expected_url}" in html


class TestBlogUrlHelpers:
    """Jinja blog_url/tag_url/category_url/archive_url link to the pages the blog writes."""

    HELPERS = (
        "{{ blog_url() }}|{{ blog_url(2) }}|{{ tag_url('Snake Case') }}|{{ tag_url() }}"
        "|{{ category_url('General') }}|{{ category_url() }}"
        "|{{ archive_url(2025) }}|{{ archive_url(2025, 2) }}|{{ archive_url('2025', '02', 1) }}"
    )

    @pytest.mark.parametrize("url_style", ["clean", "directory", "html"])
    def test_helpers_follow_blog_directory_and_url_style(self, site_factory, builder, url_style):
        site = site_factory("blog", overlay="blog_site")
        (site / "templates" / "helpers.html").write_text(self.HELPERS, encoding="utf-8")
        generator, _ = builder(
            site,
            {("blog", "directory"): "journal", ("url_style",): url_style},
            skip_images=True,
        )
        template = generator.template_processor.jinja_env.get_template("helpers.html")

        rendered = template.render()

        expected = [
            "/journal",
            "/journal/page/2",
            "/journal/tags/snake-case",
            "/journal/tags",
            "/journal/categories/general",
            "/journal/categories",
            "/journal/2025",
            "/journal/2025/02",
            "/journal/2025/02/01",
        ]
        assert rendered.split("|") == [generator.config.format_url(url) for url in expected]

    @pytest.mark.parametrize("url_style", ["clean", "directory", "html"])
    def test_archive_links_lead_to_written_files(self, site_factory, builder, url_style):
        """B98: with url_style html, archive_url gave /blog/2025/index.html for blog/2025.html."""
        site = site_factory("blog", overlay="blog_site")
        (site / "templates" / "helpers.html").write_text(
            "{{ archive_url(2025) }}|{{ archive_url(2025, 2) }}", encoding="utf-8"
        )
        generator, out = builder(site, {("url_style",): url_style}, skip_images=True)
        rendered = generator.template_processor.jinja_env.get_template("helpers.html").render()
        for url in rendered.split("|"):
            target = out / url.strip("/")
            assert target.is_file() or (target / "index.html").is_file(), url

    @pytest.mark.parametrize("url_style", ["clean", "directory", "html"])
    def test_helpers_match_the_generated_page_urls(self, site_factory, builder, url_style):
        site = site_factory("blog", overlay="blog_site")
        probes = {
            "tag.html": "SAME={{ page.url == tag_url(page.tag) }}",
            "tags.html": "SAME={{ page.url == tag_url() }}",
            "category.html": "SAME={{ page.url == category_url(page.category) }}",
            "categories.html": "SAME={{ page.url == category_url() }}",
            "blog_list.html": "SAME={{ page.url == blog_url(page.pagination.current) }}",
            "archive.html": (
                "SAME={{ page.url == archive_url(page.archive_year, page.archive_month, "
                "page.archive_day) }}"
            ),
        }
        for name, probe in probes.items():
            (site / "templates" / name).write_text(probe, encoding="utf-8")

        _, out = builder(site, {("url_style",): url_style}, skip_images=True)

        pages = [
            path
            for path in (out / "blog").rglob("*.html")
            if "SAME=" in path.read_text(encoding="utf-8")
        ]
        assert len(pages) >= 6
        for path in pages:
            assert "SAME=True" in path.read_text(encoding="utf-8"), path


BLOG_ON = {("blog", "enabled"): True}  # the minimal scaffold turns the blog off


class TestFallbackTemplates:
    """Sites without their own listing templates still get working listing pages."""

    POST = "---\ntitle: Fallback Post\ndate: 2025-02-01\ntags: [alpha]\ncategories: [general]\n---\nBody\n"

    def site_with_post(self, site_factory):
        site = site_factory("minimal")  # ships base.html and page.html only
        post = site / "content" / "blog" / "2025-02-01-fallback-post.md"
        post.parent.mkdir(parents=True, exist_ok=True)
        post.write_text(self.POST, encoding="utf-8")
        (site / "templates" / "base.html").write_text(
            "SITE-BASE {% block content %}{% endblock %}", encoding="utf-8"
        )
        return site

    @pytest.mark.parametrize(
        "output_page, expected",
        [
            ("blog/tags/alpha/index.html", "Posts Tagged: alpha"),
            ("blog/tags/index.html", "alpha"),
            ("blog/categories/general/index.html", "general"),
            ("blog/categories/index.html", "general"),
            ("blog/2025/index.html", "Fallback Post"),
        ],
    )
    def test_listing_pages_render_inside_the_site_base(
        self, site_factory, builder, output_page, expected
    ):
        site = self.site_with_post(site_factory)

        _, out = builder(site, BLOG_ON, skip_images=True)

        html = (out / output_page).read_text(encoding="utf-8")
        assert html.startswith("SITE-BASE")
        assert expected in html

    def test_site_without_base_template_gets_a_minimal_page(self, site_factory, builder):
        site = self.site_with_post(site_factory)
        (site / "templates" / "base.html").unlink()

        _, out = builder(site, BLOG_ON, skip_images=True)

        html = (out / "blog" / "tags" / "alpha" / "index.html").read_text(encoding="utf-8")
        assert '<main id="main" tabindex="-1">' in html
        assert "Posts Tagged: alpha" in html

    def test_site_template_takes_precedence(self, site_factory, builder):
        site = self.site_with_post(site_factory)
        (site / "templates" / "tag.html").write_text("OWN-TAG {{ page.tag }}", encoding="utf-8")

        _, out = builder(site, BLOG_ON, skip_images=True)

        html = (out / "blog" / "tags" / "alpha" / "index.html").read_text(encoding="utf-8")
        assert "OWN-TAG alpha" in html


class TestFigureWithoutDitheredCopy:
    def test_no_toggle_when_the_image_could_not_be_dithered(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        (site / "content" / "blog" / "broken.png").write_bytes(b"not an image")
        post = site / "content" / "blog" / "2025-02-01-hello-world.md"
        post.write_text(
            post.read_text(encoding="utf-8") + "\n![Broken](broken.png)\n", encoding="utf-8"
        )

        _, out = builder(site, {("images", "dither"): True})

        html = (out / "blog" / "2025" / "02" / "01" / "hello-world" / "index.html").read_text(
            encoding="utf-8"
        )
        figure = re.search(r'<figure[^>]*>(?:(?!</figure>).)*alt="Broken".*?</figure>', html, re.S)
        assert figure, "figure for the broken image"
        assert "request-original-btn" not in figure.group(0)


class TestCoverAltText:
    @pytest.mark.parametrize("template", ["blog", "portfolio"])
    def test_cover_alt_front_matter_is_the_covers_alt_text(
        self, site_factory, builder, image_factory, template
    ):
        site = site_factory(template)
        front_matter = "title: Covered\ndate: 2025-06-03\ncover_img: c.png\ncover_alt: A grey cat"
        write_post(site, "covered.md", front_matter)
        image_factory(site / "content" / "blog" / "c.png")

        _, out = builder(site, {"url_style": "directory"})

        [post] = out.glob("blog/**/covered/index.html")
        assert 'alt="A grey cat"' in post.read_text(encoding="utf-8")


class TestPostFrontMatter:
    def post_page(self, site_factory, builder, front_matter, template_body):
        site = site_factory("blog")
        write_post(site, "probe.md", f"title: Probe\ndate: 2025-06-03\n{front_matter}")
        (site / "templates" / "blog_post.html").write_text(template_body, encoding="utf-8")
        _, out = builder(site, {"url_style": "directory"}, skip_images=True)
        [post] = out.glob("blog/**/probe/index.html")
        return post.read_text(encoding="utf-8")

    def test_own_keys_are_on_page_like_on_a_regular_page(self, site_factory, builder):
        html = self.post_page(site_factory, builder, "series: Harbour notes", "[{{ page.series }}]")

        assert "[Harbour notes]" in html

    def test_sonnes_own_keys_win_over_front_matter(self, site_factory, builder):
        html = self.post_page(
            site_factory, builder, "url: /elsewhere\ncontent: mine", "[{{ page.url }}]{{ content }}"
        )

        assert "[/blog/2025/06/03/probe/]" in html
        assert "Body text." in html

    def test_listing_entries_carry_them_too(self, site_factory, builder):
        site = site_factory("blog")
        write_post(site, "probe.md", "title: Probe\ndate: 2025-06-03\nseries: Harbour notes")
        (site / "templates" / "blog_list.html").write_text(
            "{% for post in page.posts %}[{{ post.series }}]{% endfor %}", encoding="utf-8"
        )

        _, out = builder(site, {"url_style": "directory"}, skip_images=True)

        assert "[Harbour notes]" in (out / "blog" / "index.html").read_text(encoding="utf-8")


DITHER_ON = {("images", "dither"): True, "url_style": "directory"}


class TestPostImageCache:
    """Post images are written once; later builds leave current files alone."""

    @pytest.fixture
    def site(self, site_factory, image_factory):
        site = site_factory("blog")
        write_post(site, "pic.md", "title: Pic\ndate: 2025-06-03", '![Boat](boat.png "A boat")\n')
        image_factory(site / "content" / "blog" / "boat.png", size=(64, 64))
        return site

    @pytest.fixture
    def writes(self, monkeypatch):
        """Names of the image-writing methods BlogProcessor calls, in order."""
        from sonne.processors.blog_processor import BlogProcessor

        calls = []
        for name in ("_save_resized", "_save_dithered"):
            original = getattr(BlogProcessor, name)

            def counting(self, *args, _name=name, _original=original):
                calls.append(_name)
                return _original(self, *args)

            monkeypatch.setattr(BlogProcessor, name, counting)
        return calls

    def test_second_build_writes_nothing_and_keeps_the_markup(self, site, builder, writes):
        _, out = builder(site, DITHER_ON)
        [post] = out.glob("blog/**/pic/index.html")
        first_html = post.read_text(encoding="utf-8")
        assert writes == ["_save_resized", "_save_dithered"]
        writes.clear()

        builder(site, DITHER_ON)

        assert writes == []
        assert post.read_text(encoding="utf-8") == first_html  # size captions included

    def test_changed_dither_setting_rewrites_only_the_dithered_copy(self, site, builder, writes):
        builder(site, DITHER_ON)
        writes.clear()

        builder(site, {**DITHER_ON, ("images", "dither_colors"): 2})

        assert writes == ["_save_dithered"]

    def test_changed_transform_rewrites_both(self, site, builder, writes):
        builder(site, DITHER_ON)
        writes.clear()
        write_post(
            site,
            "pic.md",
            "title: Pic\ndate: 2025-06-03",
            '![Boat](boat.png "A boat | crop=1:2")\n',
        )

        builder(site, DITHER_ON)

        assert writes == ["_save_resized", "_save_dithered"]

    def test_changed_source_image_rewrites_both(self, site, builder, writes, image_factory):
        builder(site, DITHER_ON)
        writes.clear()
        image_factory(site / "content" / "blog" / "boat.png", size=(64, 64), color=(0, 0, 200))

        builder(site, DITHER_ON)

        assert writes == ["_save_resized", "_save_dithered"]

    def test_missing_output_is_written_again(self, site, builder, writes):
        _, out = builder(site, DITHER_ON)
        [dithered] = out.glob("blog/**/pic/dithered/boat.png")
        dithered.unlink()
        writes.clear()

        builder(site, DITHER_ON)

        assert writes == ["_save_dithered"]
        assert dithered.exists()

    def test_skip_cache_rewrites_everything(self, site, builder, writes):
        builder(site, DITHER_ON)
        writes.clear()

        builder(site, DITHER_ON, skip_cache=True)

        assert writes == ["_save_resized", "_save_dithered"]

    def test_image_that_cannot_be_processed_is_not_cached(self, site, builder, writes):
        (site / "content" / "blog" / "boat.png").write_bytes(b"not an image")
        builder(site, DITHER_ON)
        writes.clear()

        builder(site, DITHER_ON)

        assert writes == ["_save_resized", "_save_dithered"]  # the error is reported again


class TestTermSlugCollisions:
    """B62: different tags that slugify alike ("C", "C++", "C#") share one page.

    Changing slugify would move published tag URLs, so the merge stays; the
    build now says which tags were merged.
    """

    POST = "---\ntitle: P{n}\ndate: 2025-01-0{n}\ntags: [{tags}]\n---\nhi\n"

    def _site(self, site_factory, *tag_lists):
        site = site_factory("blog")
        for n, tags in enumerate(tag_lists, start=1):
            (site / "content" / "blog" / f"p{n}.md").write_text(
                self.POST.format(n=n, tags=tags), encoding="utf-8"
            )
        return site

    def test_distinct_tags_sharing_a_slug_warn(self, site_factory, builder, caplog):
        site = self._site(site_factory, '"C", "C++"', '"C#"')
        builder(site)
        warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
        collision = [w for w in warnings if "share the URL slug 'c'" in w]
        assert len(collision) == 1
        assert all(name in collision[0] for name in ("'C'", "'C++'", "'C#'"))

    def test_case_variants_merge_quietly(self, site_factory, builder, caplog):
        site = self._site(site_factory, '"Python"', '"python"')
        builder(site)
        assert not [r for r in caplog.records if "share the URL slug" in r.getMessage()]


class TestUrlPattern:
    """B97: common url_pattern values broke every post."""

    @pytest.mark.parametrize(
        "pattern,expected",
        [
            ("/{year}/{slug}/", "2025/p"),
            ("{year}/{month:02d}/{slug}", "2025/03/p"),
            ("{year}/{month}/{day}/{slug}", "2025/03/04/p"),
            ("{year}/{month:d}-{slug}", "2025/3-p"),
        ],
    )
    def test_patterns_expand_inside_the_blog_folder(self, pattern, expected):
        from datetime import datetime

        from sonne.utils.url_pattern import expand_url_pattern

        assert expand_url_pattern(pattern, datetime(2025, 3, 4), "p") == expected

    def test_leading_slash_pattern_builds_every_post(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        generator, out = builder(site, {("blog", "url_pattern"): "/{year}/{slug}/"})
        assert generator.stats.errors == []
        assert (out / "blog" / "2025" / "hello-world" / "index.html").exists()

    @pytest.mark.parametrize("pattern", ["{year}/{title}", "{month:q}/{slug}", "../{slug}"])
    def test_validate_reports_bad_patterns(self, tmp_path, pattern):
        from sonne.core.config import Config

        cfg = Config(base_dir=str(tmp_path))
        cfg.set("blog", "url_pattern", value=pattern)
        assert any("blog.url_pattern" in problem for problem in cfg.validate())


class TestPostFiles:
    def test_markdown_suffixes_and_hidden_folders(self, site_factory, builder):
        """B95: .markdown/.MD posts vanished; posts in .trash/ were published."""
        site = site_factory("blog")
        blog = site / "content" / "blog"
        for name, title in (("a.markdown", "Jekyll Post"), ("b.MD", "Upper Post")):
            (blog / name).write_text(f"---\ntitle: {title}\ndate: 2025-01-01\n---\nx\n", "utf-8")
        (blog / ".trash").mkdir()
        (blog / ".trash" / "old.md").write_text(
            "---\ntitle: Trashed\ndate: 2025-01-01\n---\nx\n", encoding="utf-8"
        )
        generator, _ = builder(site)
        titles = {post["title"] for post in generator.blog_processor.posts}
        assert {"Jekyll Post", "Upper Post"} <= titles
        assert "Trashed" not in titles

    def test_same_day_posts_have_a_stable_order(self, site_factory, builder):
        """B100: the order of same-date posts depended on the filesystem."""
        site = site_factory("blog")
        for name in ("zeta", "alpha", "mid"):
            (site / "content" / "blog" / f"{name}.md").write_text(
                f"---\ntitle: {name}\ndate: 2030-05-05\n---\nx\n", encoding="utf-8"
            )
        generator, _ = builder(site)
        newest = [p["title"] for p in generator.blog_processor.posts[:3]]
        assert newest == sorted(newest)

    def test_excerpt_shows_characters_not_entities(self, site_factory, builder):
        """B99: smarty quotes reached listing pages as &rsquo;."""
        site = site_factory("blog")
        (site / "content" / "blog" / "q.md").write_text(
            '---\ntitle: Q\ndate: 2025-01-01\n---\nIt\'s "quoted" -- Q&A\n', encoding="utf-8"
        )
        generator, _ = builder(site)
        post = next(p for p in generator.blog_processor.posts if p["title"] == "Q")
        assert "&" not in post["excerpt"].replace("Q&A", "")
        assert "It’s" in post["excerpt"]

    def test_feed_path_with_a_leading_slash_stays_in_the_output(self, site_factory, builder):
        """B96: blog.rss.path: /feed.xml wrote to the filesystem root."""
        site = site_factory("blog", overlay="blog_site")
        generator, out = builder(site, {("blog", "rss", "path"): "/feed.xml"})
        assert (out / "feed.xml").exists()
        assert generator.stats.errors == []

    def test_feed_path_outside_the_output_is_an_error(self, site_factory, builder):
        site = site_factory("blog", overlay="blog_site")
        generator, _ = builder(site, {("blog", "rss", "path"): "../escaped.xml"})
        assert any("rss" in e.lower() for e in generator.stats.errors)
        assert not (site / "escaped.xml").exists()

    def test_a_generator_can_build_twice(self, site_factory, builder):
        """B101: a second generate() listed every post twice."""
        site = site_factory("blog", overlay="blog_site")
        generator, _ = builder(site)
        count = len(generator.blog_processor.posts)
        generator.generate()
        assert len(generator.blog_processor.posts) == count

    def test_post_errors_are_reported_once(self, site_factory, builder):
        """B102: with no post collected, each post error was logged and counted twice."""
        site = site_factory("blog")
        for post in (site / "content" / "blog").glob("*.md"):
            post.unlink()
        (site / "content" / "blog" / "bad.md").write_text("---\ntitle: a: b\n---\n", "utf-8")
        generator, _ = builder(site)
        assert len(generator.stats.errors) == 1

    def test_no_blog_folder_in_the_output_without_a_blog(self, site_factory, builder):
        """B103: a site with the blog off got an empty blog/ folder."""
        _, out = builder(site_factory("minimal"))
        assert not (out / "blog").exists()


class TestExplicitSlugs:
    @pytest.mark.parametrize(
        "slug,expected",
        [("My-Post", "My-Post"), ("2020/notes", "2020/notes"), ("My Post! (v2)", "my-post-v2")],
    )
    def test_unsafe_slugs_are_slugified(self, site_factory, builder, slug, expected):
        site = site_factory("blog")
        (site / "content" / "blog" / "s.md").write_text(
            f'---\ntitle: S\ndate: 2025-01-01\nslug: "{slug}"\n---\nhi\n', encoding="utf-8"
        )
        generator, _ = builder(site)
        post = next(p for p in generator.blog_processor.posts if p["title"] == "S")
        assert post["slug"] == expected


class TestOutputCollisions:
    """B104: blog pages overwrote each other without a warning."""

    def test_posts_with_one_url_get_their_own(self, site_factory, builder):
        site = site_factory("blog")
        for n in (1, 2, 3):
            (site / "content" / "blog" / f"w{n}.md").write_text(
                f"---\ntitle: Weekly Notes\ndate: 2025-01-0{n}\n---\nnumber {n}\n", "utf-8"
            )
        generator, out = builder(site, {("blog", "url_pattern"): "{slug}"})
        urls = sorted(
            p["url"] for p in generator.blog_processor.posts if p["title"] == "Weekly Notes"
        )
        assert urls == ["weekly-notes", "weekly-notes-2", "weekly-notes-3"]
        oldest = (out / "blog" / "weekly-notes" / "index.html").read_text("utf-8")
        assert "number 1" in oldest

    def test_a_post_replaced_by_a_listing_page_warns(self, site_factory, builder, caplog):
        site = site_factory("blog")
        (site / "content" / "blog" / "t.md").write_text(
            "---\ntitle: Tags\ndate: 2025-01-01\ntags: [x]\n---\nhi\n", "utf-8"
        )
        builder(site, {("blog", "url_pattern"): "{slug}"})
        assert "Page outputs collide" in caplog.text
