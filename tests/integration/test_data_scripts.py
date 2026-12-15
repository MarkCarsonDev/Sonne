"""Data-script running bugs found by the max review (B73-B75)."""

import textwrap

from click.testing import CliRunner

from sonne.cli.commands import cli


def _script(site, name, body):
    path = site / "scripts" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(body), encoding="utf-8")


class TestScriptExit:
    """B73: sys.exit() in a script ended the whole build, often with status 0."""

    def test_sys_exit_zero_ends_only_that_script(self, site_factory, builder):
        site = site_factory("minimal")
        _script(site, "a_skip.py", "import sys\nsys.exit(0)\n")
        _script(site, "b_set.py", "sonne_var('after', 1)\n")
        generator, out = builder(site)
        assert (out / "index.html").exists()
        assert generator.variable_manager.variables["global"]["data"]["after"] == 1
        assert generator.stats.errors == []

    def test_nonzero_exit_is_a_build_error(self, site_factory):
        site = site_factory("minimal")
        _script(site, "fail.py", "import sys\nsys.exit('no API key')\n")
        result = CliRunner().invoke(cli, ["build", "-p", str(site), "--no-progress"])
        assert result.exit_code == 1
        assert (site / "output" / "index.html").exists()
        assert "fail.py" in result.output

    def test_script_that_raises_is_a_build_error(self, site_factory, builder):
        site = site_factory("minimal")
        _script(site, "boom.py", "raise ValueError('boom')\n")
        generator, _ = builder(site)
        assert any("boom.py" in e for e in generator.stats.errors)


def test_scripts_can_import_their_underscore_helpers(site_factory, builder):
    """B74: README says scripts/_*.py hold shared helpers; importing them failed."""
    site = site_factory("minimal")
    _script(site, "_helpers.py", "def team():\n    return ['Ada']\n")
    _script(site, "team.py", "from _helpers import team\nsonne_var('team', team())\n")
    generator, _ = builder(site)
    assert generator.variable_manager.variables["global"]["data"]["team"] == ["Ada"]
    assert generator.stats.errors == []


def test_helpers_are_reloaded_on_the_next_build(site_factory, builder):
    site = site_factory("minimal")
    _script(site, "_helpers.py", "VALUE = 1\n")
    _script(site, "v.py", "from _helpers import VALUE\nsonne_var('v', VALUE)\n")
    builder(site)
    _script(site, "_helpers.py", "VALUE = 2\n")
    generator, _ = builder(site)
    assert generator.variable_manager.variables["global"]["data"]["v"] == 2


def test_script_api_works_in_the_scripts_own_threads(site_factory, builder):
    """B75: the API found the build through a ContextVar that threads don't inherit."""
    site = site_factory("minimal")
    _script(
        site,
        "threaded.py",
        """
        from concurrent.futures import ThreadPoolExecutor
        from sonne.script_api import sonne_config, sonne_var

        with ThreadPoolExecutor(2) as pool:
            titles = list(pool.map(lambda _: sonne_config("site", "title"), range(2)))
        sonne_var("titles", titles)
        """,
    )
    generator, _ = builder(site)
    assert generator.stats.errors == []
    titles = generator.variable_manager.variables["global"]["data"]["titles"]
    assert len(titles) == 2 and titles[0]
