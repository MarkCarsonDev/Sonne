"""Characterization + regression tests for sonne.core.config."""

import copy

import pytest
import yaml

import sonne.core.config as config_module
from sonne.core.config import Config


def write_yaml(path, data):
    path.write_text(yaml.safe_dump(data), encoding="utf-8")


class TestGetSet:
    def test_defaults_without_config_file(self, tmp_path):
        cfg = Config(base_dir=str(tmp_path))
        assert cfg.config_path is None
        assert cfg.get("site", "title") == "My Sonne Site"
        assert cfg.get("blog", "posts_per_page") == 10
        assert cfg.get("does", "not", "exist", default=5) == 5

    def test_set_creates_nested_keys(self, tmp_path):
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("custom", "nested", "key", value=1)
        assert cfg.get("custom", "nested", "key") == 1

    def test_user_config_overrides_defaults(self, tmp_path):
        write_yaml(tmp_path / "sonne.yaml", {"site": {"title": "Override"}})
        cfg = Config(base_dir=str(tmp_path))
        assert cfg.get("site", "title") == "Override"
        # untouched defaults survive the merge
        assert cfg.get("site", "language") == "en"


class TestConfigDiscovery:
    def test_finds_config_in_base_dir(self, tmp_path):
        write_yaml(tmp_path / "sonne.yaml", {"site": {"title": "Here"}})
        cfg = Config(base_dir=str(tmp_path))
        assert cfg.config_path and cfg.config_path.endswith("sonne.yaml")

    def test_finds_config_in_parent_dir(self, tmp_path):
        # Current (pinned) behavior: config discovery walks up parent dirs.
        write_yaml(tmp_path / "sonne.yaml", {"site": {"title": "Parent"}})
        sub = tmp_path / "sub"
        sub.mkdir()
        cfg = Config(base_dir=str(sub))
        assert cfg.get("site", "title") == "Parent"


class TestUrlStyle:
    def test_default_environment_is_prod_clean(self, tmp_path):
        cfg = Config(base_dir=str(tmp_path))
        assert cfg.get_url_style() == "clean"

    def test_dev_environment_uses_directory(self, tmp_path):
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("environment", value="dev")
        assert cfg.get_url_style() == "directory"

    @pytest.mark.parametrize(
        "style,url,expected",
        [
            ("html", "/about", "/about.html"),
            ("html", "/about/", "/about/index.html"),
            ("directory", "/about", "/about/"),
            ("clean", "/about/", "/about"),
            ("clean", "/", "/"),
        ],
    )
    def test_format_url(self, tmp_path, style, url, expected):
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("url_style", value=style)
        assert cfg.format_url(url) == expected

    def test_external_urls_untouched(self, tmp_path):
        cfg = Config(base_dir=str(tmp_path))
        assert cfg.format_url("https://example.com/x") == "https://example.com/x"

    @pytest.mark.parametrize(
        "style,url,expected",
        [
            ("html", "/about#team", "/about.html#team"),
            ("html", "/about?x=1", "/about.html?x=1"),
            ("html", "/about/#team", "/about/index.html#team"),
            ("directory", "/about#team", "/about/#team"),
            ("directory", "/about?x=1#y", "/about/?x=1#y"),
            ("clean", "/about/#team", "/about#team"),
            ("html", "#team", "#team"),
        ],
    )
    def test_query_and_fragment_stay_at_the_end(self, tmp_path, style, url, expected):
        """B63: the style suffix goes on the path, not after a ?query or #fragment."""
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("url_style", value=style)
        assert cfg.format_url(url) == expected

    @pytest.mark.parametrize("style", ["html", "directory", "clean"])
    @pytest.mark.parametrize(
        "url", ["//cdn.example.com/x", "mailto:a@example.com", "tel:+15551234", "data:,x"]
    )
    def test_non_path_urls_untouched(self, tmp_path, style, url):
        """B63: URLs with a scheme, and protocol-relative ones, are not site paths."""
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("url_style", value=style)
        assert cfg.format_url(url) == url


class TestUnreadableConfig:
    """B56: a config file that cannot be read stops the build.

    It used to be logged and replaced by the defaults, so a build "succeeded"
    and published a placeholder site.
    """

    def test_invalid_yaml_raises(self, tmp_path):
        (tmp_path / "sonne.yaml").write_text('site:\n  title: "oops\n', encoding="utf-8")
        with pytest.raises(config_module.ConfigError, match=r"sonne\.yaml"):
            Config(base_dir=str(tmp_path))

    def test_invalid_json_raises(self, tmp_path):
        (tmp_path / "sonne.json").write_text('{"site": ', encoding="utf-8")
        with pytest.raises(config_module.ConfigError, match=r"sonne\.json"):
            Config(base_dir=str(tmp_path))

    def test_non_mapping_raises(self, tmp_path):
        (tmp_path / "sonne.yaml").write_text("- just\n- a list\n", encoding="utf-8")
        with pytest.raises(config_module.ConfigError, match="mapping"):
            Config(base_dir=str(tmp_path))

    def test_empty_file_means_defaults(self, tmp_path):
        (tmp_path / "sonne.yaml").write_text("", encoding="utf-8")
        assert Config(base_dir=str(tmp_path)).get("site", "title") == "My Sonne Site"

    @pytest.mark.parametrize(
        "name,text",
        [("sonne.yaml", "site:\n  title: Bom\n"), ("sonne.json", '{"site": {"title": "Bom"}}')],
    )
    def test_byte_order_mark_is_ignored(self, tmp_path, name, text):
        """B57: editors on Windows may start UTF-8 files with a byte order mark."""
        (tmp_path / name).write_bytes("\ufeff".encode() + text.encode())
        assert Config(base_dir=str(tmp_path)).get("site", "title") == "Bom"

    def test_build_exits_nonzero(self, tmp_path):
        from click.testing import CliRunner

        from sonne.cli.commands import cli

        (tmp_path / "sonne.yaml").write_text('site:\n  title: "oops\n', encoding="utf-8")
        result = CliRunner().invoke(cli, ["build", "-p", str(tmp_path), "--no-progress"])
        assert result.exit_code != 0
        assert not (tmp_path / "output" / "index.html").exists()


class TestKnownBugs:
    def test_loading_config_does_not_mutate_defaults(self, tmp_path):
        write_yaml(
            tmp_path / "sonne.yaml",
            {
                "images": {"sizes": [100]},
                "site": {"keywords": ["x"]},
            },
        )
        snapshot = copy.deepcopy(config_module.DEFAULT_CONFIG)
        Config(base_dir=str(tmp_path))
        assert snapshot == config_module.DEFAULT_CONFIG

    def test_user_formats_list_replaces_default(self, tmp_path):
        write_yaml(tmp_path / "sonne.yaml", {"images": {"formats": ["png"]}})
        cfg = Config(base_dir=str(tmp_path))
        assert cfg.get("images", "formats") == ["png"]

    def test_validate_rejects_zero_posts_per_page(self, tmp_path):
        cfg = Config(base_dir=str(tmp_path))
        cfg.set("blog", "posts_per_page", value=0)
        assert any("posts_per_page" in w for w in cfg.validate())

    def test_deprecated_key_names_are_aliased(self, tmp_path):
        write_yaml(
            tmp_path / "sonne.yaml",
            {
                "images": {"parallel_processing": False, "max_workers": 2},
            },
        )
        import sonne.core.deprecations  # noqa: F401  (must exist)

        cfg = Config(base_dir=str(tmp_path))
        assert cfg.get("images", "parallel") is False
        assert cfg.get("images", "parallel_workers") == 2


def config_with(tmp_path, *settings):
    """A default Config with each (keys..., value) setting applied."""
    cfg = Config(base_dir=str(tmp_path))
    for *keys, value in settings:
        cfg.set(*keys, value=value)
    return cfg


class TestValidate:
    def test_defaults_are_valid(self, tmp_path):
        assert Config(base_dir=str(tmp_path)).validate() == []

    @pytest.mark.parametrize(
        "setting, expected",
        [
            (("site", {}), "Missing 'site' configuration section"),
            (("site", "title", ""), "Site title is not set"),
            (("site", "base_url", ""), "Site base_url is not set"),
            (
                ("site", "base_url", "https://user.github.io/repo/"),
                "site.base_url has a path (/repo/), but Sonne's links start at the "
                "domain root: serve the site at https://user.github.io/ or links will break",
            ),
            (("paths", {}), "Missing 'paths' configuration section"),
            (("paths", "templates", ""), "Required path 'templates' is not set"),
            (("images", "formats", "webp"), "images.formats should be a list"),
            (("images", "sizes", 800), "images.sizes should be a list"),
            (("images", "sizes", [800, -1]), "images.sizes should contain only positive integers"),
            (("blog", "directory", ""), "blog.directory is empty; using 'blog'"),
            (("blog", "template", ""), "Blog is enabled but template is not set"),
            (("blog", "posts_per_page", True), "blog.posts_per_page must be a positive integer"),
            (("serve", "port", 70000), "serve.port must be an integer between 0 and 65535"),
            (("serve", "port", "80"), "serve.port must be an integer between 0 and 65535"),
            (
                ("environment", "staging"),
                "environment 'staging' has no url_style entry; the 'clean' URL style will be used",
            ),
        ],
    )
    def test_each_problem_is_reported(self, tmp_path, setting, expected):
        assert config_with(tmp_path, setting).validate() == [expected]

    @pytest.mark.parametrize("base_url", ["https://example.com", "https://example.com/", ""])
    def test_base_url_at_the_domain_root_is_fine(self, tmp_path, base_url):
        problems = config_with(tmp_path, ("site", "base_url", base_url)).validate()
        assert not [p for p in problems if "has a path" in p]

    def test_disabled_blog_is_not_validated(self, tmp_path):
        cfg = config_with(tmp_path, ("blog", "enabled", False), ("blog", "directory", ""))

        assert cfg.validate() == []


class TestNoEffectKeys:
    def test_deprecated_no_effect_keys_are_accepted_and_dropped(self, tmp_path):
        (tmp_path / "sonne.yaml").write_text(
            "build:\n  incremental: false\n  show_page_size: true\n"
            "security:\n  csp:\n    enabled: true\n",
            encoding="utf-8",
        )

        with pytest.warns(DeprecationWarning, match="has no effect and will be removed"):
            cfg = Config(base_dir=str(tmp_path))

        assert cfg.get("build", "show_page_size") is True
        assert cfg.get("build", "incremental") is None
        assert cfg.get("security") == {}
        assert cfg.validate() == []


class TestSave:
    def test_unsupported_extension_leaves_existing_file_intact(self, tmp_path):
        target = tmp_path / "settings.toml"
        target.write_text("keep = true\n", encoding="utf-8")
        cfg = Config(base_dir=str(tmp_path))

        cfg.save(str(target))

        assert target.read_text(encoding="utf-8") == "keep = true\n"

    def test_yaml_round_trip(self, tmp_path):
        cfg = config_with(tmp_path, ("site", "title", "Saved"))
        target = tmp_path / "out" / "sonne.yaml"

        cfg.save(str(target))

        assert Config(str(target), base_dir=str(tmp_path)).get("site", "title") == "Saved"


class TestBlogDirectory:
    @pytest.mark.parametrize("configured", [None, "", "blog", "posts", "posts/"])
    def test_one_resolution_of_the_blog_directory(self, tmp_path, configured):
        cfg = config_with(tmp_path, ("blog", "directory", configured))

        expected = "posts" if configured and configured.startswith("posts") else "blog"
        assert cfg.blog_directory() == expected

    def test_validate_says_empty_directory_falls_back(self, tmp_path):
        cfg = config_with(tmp_path, ("blog", "directory", ""))

        assert cfg.validate() == ["blog.directory is empty; using 'blog'"]


class TestSectionShapes:
    @pytest.mark.parametrize("keys", [("images",), ("blog", "taxonomies"), ("serve",)])
    def test_scalar_for_a_mapping_section_warns(self, tmp_path, keys):
        cfg = config_with(tmp_path, (*keys, "yes"))

        assert f"{'.'.join(keys)} should be a mapping (got 'yes')" in cfg.validate()

    @pytest.mark.parametrize("value", [False, True])
    def test_rss_accepts_a_boolean(self, tmp_path, value):
        cfg = config_with(tmp_path, ("blog", "rss", value))

        assert cfg.validate() == []
