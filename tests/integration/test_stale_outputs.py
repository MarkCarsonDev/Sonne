"""B59: a build removes what the previous build rendered and this one did not.

Deleted pages, posts turned back into drafts and tags no post uses stayed
in the output folder, and were deployed, until a ``--clean`` build.
"""

POST = "---\ntitle: Secret\ndate: 2025-01-01\ntags: [zzzunique]\n{extra}---\nhi\n"


def _html_mentioning(out, text):
    return [p for p in out.rglob("*.html") if text in p.read_text("utf-8")]


def test_unpublished_post_and_its_tag_page_are_removed(site_factory, builder, image_factory):
    site = site_factory("blog")
    post = site / "content" / "blog" / "secret.md"
    post.write_text(POST.format(extra="") + "\n![x](pic.png)\n", encoding="utf-8")
    image_factory(site / "content" / "blog" / "pic.png")
    _, out = builder(site)
    assert _html_mentioning(out, "Secret")
    assert list(out.rglob("pic.png"))
    assert list(out.rglob("zzzunique"))

    post.write_text(POST.format(extra="draft: true\n"), encoding="utf-8")
    builder(site)
    assert _html_mentioning(out, "Secret") == []
    assert list(out.rglob("pic.png")) == []
    assert list(out.rglob("zzzunique")) == []


def test_deleted_page_is_removed(site_factory, builder):
    site = site_factory("minimal")
    page = site / "content" / "gone.md"
    page.write_text("---\ntitle: Gone Page\n---\nbye\n", encoding="utf-8")
    _, out = builder(site)
    assert _html_mentioning(out, "Gone Page")
    page.unlink()
    builder(site)
    assert _html_mentioning(out, "Gone Page") == []
    assert not (out / "gone").exists()


def test_files_sonne_did_not_render_are_kept(site_factory, builder):
    site = site_factory("minimal")
    _, out = builder(site)
    (out / "CNAME").write_text("example.com", encoding="utf-8")
    (out / "verify.html").write_text("google-site-verification", encoding="utf-8")
    builder(site)
    assert (out / "CNAME").exists()
    assert (out / "verify.html").exists()


def test_changed_url_style_removes_the_old_layout(site_factory, builder):
    site = site_factory("minimal")
    (site / "content" / "about.md").write_text("---\ntitle: About\n---\nx\n", encoding="utf-8")
    _, out = builder(site, {"url_style": "html"})
    assert (out / "about.html").exists()
    builder(site, {"url_style": "directory"})
    assert (out / "about" / "index.html").exists()
    assert not (out / "about.html").exists()


class TestOnlyRenderedPagesAreChecked:
    """B116: HTML copied from static/ was given size labels and failed a11y builds."""

    def test_static_html_is_left_alone(self, site_factory, builder):
        site = site_factory("minimal")
        vendored = site / "static" / "vendor" / "docs.html"
        vendored.parent.mkdir(parents=True)
        vendored.write_text("<html><body><img src='x.png'></body></html>", encoding="utf-8")
        generator, out = builder(
            site,
            {("build", "show_page_size"): True, ("build", "accessibility_checks"): "error"},
        )
        assert (out / "vendor" / "docs.html").read_text("utf-8") == vendored.read_text("utf-8")
        assert "vendor/docs.html" not in generator.accessibility_report.pages
        assert "page-size" in (out / "index.html").read_text("utf-8").lower()
