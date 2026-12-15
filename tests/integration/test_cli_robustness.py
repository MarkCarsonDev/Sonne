"""CLI and config bugs found by the max review (B76-B90)."""

import json
import os

import pytest
import yaml
from click.testing import CliRunner

import sonne.core.config as config_module
from sonne.cli.commands import cli
from sonne.core.config import Config


def _build(*args):
    return CliRunner().invoke(cli, ["build", "--no-progress", *args])


def _set_config(site, **sections):
    path = site / "sonne.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    for section, values in sections.items():
        if isinstance(values, dict):
            data.setdefault(section, {}).update(values)
        else:
            data[section] = values
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


class TestConfigFile:
    @pytest.mark.parametrize("name", ["site.toml", "prod.conf"])
    def test_unsupported_config_format_is_an_error(self, tmp_path, name):
        """B76: an unreadable format used to mean "build with the defaults"."""
        (tmp_path / name).write_text("title = 'x'\n", encoding="utf-8")
        with pytest.raises(config_module.ConfigError, match="format"):
            Config(str(tmp_path / name), base_dir=str(tmp_path))

    def test_config_path_that_is_a_folder_is_an_error(self, tmp_path):
        (tmp_path / "conf.yaml").mkdir()
        with pytest.raises(config_module.ConfigError):
            Config(str(tmp_path / "conf.yaml"), base_dir=str(tmp_path))

    def test_missing_explicit_config_fails_the_build(self, site_factory):
        site = site_factory("minimal")
        result = _build("-p", str(site), "-c", str(site / "nope.yml"))
        assert result.exit_code != 0


@pytest.mark.parametrize("configured", ["writing\\posts", "/writing/posts/", "writing//posts"])
def test_blog_directory_with_backslashes_is_normalized(tmp_path, configured):
    """B77: a Windows-style blog.directory broke the blog on Linux and macOS."""
    cfg = Config(base_dir=str(tmp_path))
    cfg.set("blog", "directory", value=configured)
    assert cfg.blog_directory() == "writing/posts"


class TestYamlOneOneValues:
    """B78: `language: no` loaded as False; empty titles printed "None"."""

    @pytest.mark.parametrize("value", [False, None, 3, ""])
    def test_language_must_be_a_non_empty_string(self, tmp_path, value):
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("site", "language", value=value)
        assert any("site.language" in p for p in cfg.validate())

    def test_empty_title_and_author_fall_back(self, site_factory, builder):
        site = site_factory("blog")
        (site / "content" / "blog" / "x.md").write_text(
            "---\ntitle:\nauthor:\ndate: 2025-01-01\n---\nhi\n", encoding="utf-8"
        )
        generator, out = builder(site)
        post = next(p for p in generator.blog_processor.posts if p["source_path"].endswith("x.md"))
        assert post["title"] == "Untitled"
        assert post["author"]
        assert "<author>None</author>" not in (out / "feed.xml").read_text("utf-8")


def test_running_from_a_subfolder_builds_the_site_above(site_factory, monkeypatch):
    """B79: from content/ the build quietly made content/output and content/.cache."""
    site = site_factory("minimal")
    monkeypatch.chdir(site / "content")
    result = _build()
    assert result.exit_code == 0, result.output
    assert (site / "output" / "index.html").exists()
    assert not (site / "content" / "output").exists()
    assert not (site / "content" / ".cache").exists()


class TestTemplateValidation:
    def test_filters_registered_by_scripts_do_not_cancel_the_build(self, site_factory):
        """B80: validation ran before scripts registered their filters."""
        site = site_factory("minimal")
        (site / "scripts").mkdir(exist_ok=True)
        (site / "scripts" / "f.py").write_text("sonne_filter('shout', str.upper)\n", "utf-8")
        page = site / "templates" / "page.html"
        page.write_text(
            page.read_text("utf-8").replace("{{ page.title }}", "{{ page.title | shout }}", 1),
            encoding="utf-8",
        )
        result = _build("-p", str(site))  # no TTY, no --yes
        assert result.exit_code == 0, result.output

    def test_a_filter_nobody_registers_still_fails_the_build(self, site_factory):
        site = site_factory("minimal")
        page = site / "templates" / "page.html"
        page.write_text(
            page.read_text("utf-8").replace("{{ page.title }}", "{{ page.title | nosuch }}", 1),
            encoding="utf-8",
        )
        assert _build("-p", str(site), "--yes").exit_code != 0

    def test_site_without_a_templates_folder_builds(self, tmp_path):
        """B81: a missing templates/ folder cancelled non-interactive builds."""
        (tmp_path / "sonne.yaml").write_text("site:\n  title: Bare\n", encoding="utf-8")
        (tmp_path / "content").mkdir()
        (tmp_path / "content" / "index.md").write_text("# Hi\n", encoding="utf-8")
        result = _build("-p", str(tmp_path))
        assert result.exit_code == 0, result.output
        assert (tmp_path / "output" / "index.html").exists()


class TestNew:
    def test_new_in_the_current_folder_uses_its_name(self, tmp_path, monkeypatch):
        """B82: `sonne new -p .` wrote an empty title."""
        target = tmp_path / "my-blog"
        target.mkdir()
        monkeypatch.chdir(target)
        result = CliRunner().invoke(cli, ["new", "-p", ".", "-t", "minimal"])
        assert result.exit_code == 0, result.output
        config = yaml.safe_load((target / "sonne.yaml").read_text("utf-8"))
        assert config["site"]["title"] == "my-blog"

    def test_new_keeps_comments_and_writes_unicode(self, tmp_path):
        """B83: the title was set by a YAML round trip that dropped comments."""
        target = tmp_path / "Café Solaire"
        result = CliRunner().invoke(cli, ["new", "-p", str(target), "-t", "solar"])
        assert result.exit_code == 0, result.output
        text = (target / "sonne.yaml").read_text("utf-8")
        assert "#" in text
        assert yaml.safe_load(text)["site"]["title"] == "Café Solaire"
        assert "Café Solaire" in text


def test_quiet_build_prints_nothing_on_success(site_factory):
    """B84: -q still printed the banner, the output path and the a11y summary."""
    site = site_factory("minimal")
    result = CliRunner().invoke(cli, ["-q", "build", "-p", str(site)])
    assert result.exit_code == 0
    assert result.output.strip() == ""


def test_paths_with_markup_characters_do_not_break_the_build(site_factory, tmp_path):
    """B85: rich read "[/x]" in a folder name as markup and crashed after building."""
    import shutil

    from sonne.cli import commands

    site = tmp_path / "mk[/x]"
    shutil.copytree(site_factory("minimal"), site)
    previous = commands.console
    commands.console = commands.Console(file=open(os.devnull, "w"))  # noqa: SIM115
    try:
        result = _build("-p", str(site))
    finally:
        commands.console.file.close()
        commands.console = previous
    assert result.exit_code == 0, result.output


def test_migrate_reads_a_config_with_a_byte_order_mark(tmp_path):
    """B86: builds accepted such a file, `sonne migrate` did not."""
    config = {"site": {"title": "T"}, "images": {"max_workers": 2}}
    (tmp_path / "sonne.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(config).encode())
    result = CliRunner().invoke(cli, ["migrate", "-p", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "max_workers" in result.output


class TestServe:
    def test_accessibility_errors_do_not_stop_serve(self, site_factory):
        """B87: with accessibility_checks: error, serve refused to start."""
        from sonne.cli.commands import _rebuild_site

        site = site_factory("minimal")
        _set_config(site, build={"accessibility_checks": "error"})
        (site / "content" / "bad.md").write_text(
            '---\ntitle: Bad\n---\n<img src="/x.png">\n', encoding="utf-8"
        )
        generator = _rebuild_site(str(site))
        assert generator.accessibility_report is not None
        assert generator.accessibility_report.blocking_count > 0

    def test_serve_uses_the_folder_the_build_wrote(self, site_factory):
        """B89: an empty paths.output built into output/ but served the site folder."""
        from sonne.cli.commands import _initial_build_or_exit

        site = site_factory("minimal")
        _set_config(site, paths={"output": ""})
        assert _initial_build_or_exit(str(site), False) == str(site / "output")

    def test_deleted_folder_is_a_change(self, tmp_path):
        """B90: moving a folder to the trash reported only a directory deletion."""
        from types import SimpleNamespace

        from sonne.cli.commands import _paths_touched_by

        gone = str(tmp_path / "content" / "projects")
        event = SimpleNamespace(event_type="deleted", is_directory=True, src_path=gone)
        assert _paths_touched_by(event) == [gone]
        modified = SimpleNamespace(event_type="modified", is_directory=True, src_path=gone)
        assert _paths_touched_by(modified) == []

    def test_source_folders_outside_the_site_are_watched(self, tmp_path):
        """B90: paths.templates: ../shared/templates was never observed."""
        from sonne.cli.commands import SiteRebuilder

        site = tmp_path / "site"
        shared = tmp_path / "shared" / "templates"
        shared.mkdir(parents=True)
        site.mkdir()
        config = Config(base_dir=str(site))
        config.set("paths", "templates", value="../shared/templates")
        rebuilder = SiteRebuilder(str(site), config)
        assert rebuilder.outside_folders() == [shared]
        assert rebuilder.affects_site(str(shared / "page.html"))

    def test_a_config_edit_starts_watching_new_folders(self, tmp_path):
        from sonne.cli.commands import SiteRebuilder

        site = tmp_path / "site"
        site.mkdir()
        (tmp_path / "elsewhere").mkdir()
        rebuilder = SiteRebuilder(str(site), Config(base_dir=str(site)))
        seen = []
        rebuilder.on_new_outside_folder = seen.append
        config = Config(base_dir=str(site))
        config.set("paths", "static", value="../elsewhere")
        rebuilder.watch_config(config)
        assert seen == [tmp_path / "elsewhere"]
        assert rebuilder.affects_site(str(tmp_path / "elsewhere" / "a.css"))
