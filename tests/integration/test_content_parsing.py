"""Front matter and Markdown parsing bugs found by the max review (B65-B72)."""

import pytest
from click.testing import CliRunner

from sonne.cli.commands import cli


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _build(site):
    return CliRunner().invoke(cli, ["build", "-p", str(site), "--no-progress", "--yes"])


def _html_mentioning(out, text):
    return [p for p in out.rglob("*.html") if text in p.read_text("utf-8")]


class TestUnreadableFrontMatter:
    """B65: a draft went live when its front matter could not be read."""

    def test_draft_with_a_yaml_error_is_not_published(self, site_factory, builder):
        site = site_factory("blog")
        _write(
            site / "content" / "blog" / "secret.md",
            "---\ntitle: Docker: lessons learned\ndate: 2025-01-01\ndraft: true\n---\n"
            "Top secret body.\n",
        )
        generator, out = builder(site)
        assert _html_mentioning(out, "Top secret body") == []
        assert "secret.md" in " ".join(generator.stats.errors)

    def test_front_matter_at_the_very_end_of_the_file_is_read(self, site_factory, builder):
        site = site_factory("blog")
        _write(
            site / "content" / "blog" / "eof.md",
            "---\ntitle: Eof\ndate: 2025-01-01\ndraft: true\n---",
        )
        _, out = builder(site)
        assert not [
            p for p in out.rglob("*.html") if "/eof" in p.as_posix() or "untitled" in p.as_posix()
        ]

    def test_page_with_non_mapping_front_matter_fails_alone(self, site_factory, builder):
        site = site_factory("minimal")
        _write(site / "content" / "wip.md", "---\nThis page is under construction.\n---\n\nBody\n")
        generator, out = builder(site)
        assert (out / "index.html").exists()  # the rest of the site is built
        assert not (out / "wip").exists()
        assert "wip.md" in " ".join(generator.stats.errors)

    def test_cli_build_fails(self, site_factory):
        site = site_factory("minimal")
        _write(site / "content" / "bad.md", "---\ntitle: a: b\n---\nx\n")
        assert _build(site).exit_code != 0


class TestMarkdownBody:
    def test_word_colon_first_lines_are_kept(self, site_factory, builder):
        """B66: the `meta` extension ate "Update: ..." lines as metadata."""
        site = site_factory("minimal")
        _write(
            site / "content" / "faq.md",
            "---\ntitle: FAQ\n---\n\nQ: Do you ship abroad?\nA: Yes, everywhere.\n",
        )
        _, out = builder(site)
        text = (out / "faq" / "index.html").read_text("utf-8")
        assert "Do you ship abroad?" in text and "Yes, everywhere." in text


class TestContentJinja:
    PAGE = "---\ntitle: J\njinja: true\n---\n{body}\n"

    def test_jinja_error_fails_the_build(self, site_factory, builder):
        """B67: a failed content-Jinja render was published as raw source."""
        site = site_factory("minimal")
        _write(site / "content" / "jp.md", self.PAGE.format(body="{{ site.title | uppper }}"))
        generator, _ = builder(site)
        assert any("jp.md" in e for e in generator.stats.errors)

    def test_html_from_variables_is_not_escaped(self, site_factory, builder):
        """B68: content Jinja is not autoescaped (README); it was."""
        site = site_factory("minimal")
        _write(site / "data" / "snippets.yaml", "badge: '<span class=\"badge\">new</span>'\n")
        _write(site / "content" / "jp.md", self.PAGE.format(body="Hi {{ data.snippets.badge }}"))
        _, out = builder(site)
        assert '<span class="badge">new</span>' in (out / "jp" / "index.html").read_text("utf-8")


class TestTemplateFilters:
    def _page_with_template(self, site, template_body, front_matter):
        _write(site / "templates" / "t.html", template_body)
        _write(site / "content" / "p.md", f"---\ntemplate: t.html\n{front_matter}---\nbody\n")

    def test_markdown_filter_output_is_markup(self, site_factory, builder):
        """B69: {{ x | markdown }} printed escaped tags."""
        site = site_factory("minimal")
        self._page_with_template(site, "{{ page.intro | markdown }}", "intro: Some **bold**\n")
        _, out = builder(site)
        assert "<strong>bold</strong>" in (out / "p" / "index.html").read_text("utf-8")

    @pytest.mark.parametrize(
        "value,expected", [('"2025-04-01"', "01 Apr 2025"), ("January 2025", "January 2025")]
    )
    def test_date_filter_accepts_strings(self, site_factory, builder, value, expected):
        """B70: | date crashed on dates that YAML or JSON left as strings."""
        site = site_factory("minimal")
        self._page_with_template(site, '{{ page.date | date("%d %b %Y") }}', f"date: {value}\n")
        generator, out = builder(site)
        assert generator.stats.errors == []
        assert expected in (out / "p" / "index.html").read_text("utf-8")


def test_post_without_a_post_template_keeps_its_title(site_factory, builder):
    """B71: a post rendered without blog_post.html was titled "Untitled"."""
    site = site_factory("minimal")
    _write(
        site / "content" / "blog" / "hello.md",
        "---\ntitle: My First Post\ndate: 2025-03-04\n---\nHi\n",
    )
    _, out = builder(site, {("blog", "enabled"): True})
    text = next(out.rglob("my-first-post/index.html")).read_text("utf-8")
    assert "<title>My First Post" in text


def test_heading_ids_use_the_canonical_slug(site_factory, builder):
    """B72: heading ids came from Python-Markdown's own slugify, not Sonne's."""
    from sonne.utils.text import slugify

    site = site_factory("minimal")
    _write(site / "content" / "h.md", "---\ntitle: H\n---\n## Über uns\n")
    _, out = builder(site)
    assert f'id="{slugify("Über uns")}"' in (out / "h" / "index.html").read_text("utf-8")
