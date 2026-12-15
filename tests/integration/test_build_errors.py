"""B61: a build in which pages failed to render must not report success.

Failed pages are still written (as an error page, which `sonne serve`
shows in the browser), but `sonne build` exits non-zero so CI does not
deploy them.
"""

from click.testing import CliRunner

from sonne.cli.commands import cli


def _build(site):
    return CliRunner().invoke(cli, ["build", "-p", str(site), "--no-progress"])


def test_missing_named_template_fails_the_build(site_factory):
    site = site_factory("minimal")
    (site / "content" / "bad.md").write_text(
        "---\ntitle: Bad\ntemplate: nope.html\n---\nhi\n", encoding="utf-8"
    )
    result = _build(site)
    assert result.exit_code != 0
    assert "nope.html" in result.output


def test_template_that_raises_fails_the_build(site_factory):
    site = site_factory("minimal")
    (site / "templates" / "broken.html").write_text(
        "{{ page.title.missing_method() }}", encoding="utf-8"
    )
    (site / "content" / "bad.md").write_text(
        "---\ntitle: Bad\ntemplate: broken.html\n---\nhi\n", encoding="utf-8"
    )
    assert _build(site).exit_code != 0


def test_post_with_a_missing_named_template_fails_the_build(site_factory):
    site = site_factory("blog")
    (site / "content" / "blog" / "bad.md").write_text(
        "---\ntitle: Bad Post\ndate: 2025-01-01\ntemplate: nope.html\n---\nhi\n",
        encoding="utf-8",
    )
    assert _build(site).exit_code != 0


def test_errors_are_counted_in_the_statistics(site_factory, builder):
    site = site_factory("minimal")
    (site / "content" / "bad.md").write_text(
        "---\ntitle: Bad\ntemplate: nope.html\n---\nhi\n", encoding="utf-8"
    )
    generator, out = builder(site)
    assert len(generator.stats.errors) == 1
    assert "nope.html" in generator.stats.errors[0]
    assert (out / "bad" / "index.html").exists()  # still written, for serve


def test_missing_default_page_template_is_not_an_error(site_factory):
    """A site without page.html gets plain pages; that is a supported setup."""
    site = site_factory("minimal")
    (site / "templates" / "page.html").unlink()
    for page in (site / "content").glob("*.md"):  # the starter's pages name page.html
        page.unlink()
    (site / "content" / "index.md").write_text("---\ntitle: Home\n---\nhi\n", encoding="utf-8")
    result = _build(site)
    assert result.exit_code == 0, result.output


def test_clean_site_builds_with_exit_code_zero(site_factory):
    assert _build(site_factory("blog")).exit_code == 0
