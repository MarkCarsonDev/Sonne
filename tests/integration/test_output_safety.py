"""B55: the output directory must never be (or overlap) the site's sources.

``sonne build --clean`` empties paths.output. Pointed at the site itself or
a source folder, it used to delete the site's content, templates and config.
"""

import pytest
from click.testing import CliRunner

from sonne.cli.commands import cli
from sonne.core.config import Config
from sonne.core.site_generator import SiteGenerator, UnsafeOutputDirectory


def _generator(site, output):
    config = Config(base_dir=str(site))
    config.set("paths", "output", value=output)
    return SiteGenerator(config, base_dir=str(site))


@pytest.mark.parametrize(
    "output",
    [
        ".",  # the site directory itself
        "..",  # a folder containing the site
        "content",  # a source folder
        "content/out",  # inside a source folder: pages would be rebuilt from output
        "templates",
        "static",
    ],
)
def test_output_overlapping_the_site_is_refused(site_factory, output):
    site = site_factory("blog")
    with pytest.raises(UnsafeOutputDirectory, match=r"paths\.output"):
        _generator(site, output)


def test_output_beside_the_site_is_allowed(site_factory, tmp_path):
    site = site_factory("minimal")
    generator = _generator(site, str(tmp_path / "deploy"))
    assert generator.paths["output"] == str(tmp_path / "deploy")


def test_clean_build_with_output_dot_keeps_the_site(site_factory):
    site = site_factory("blog")
    config_file = site / "sonne.yaml"
    config_file.write_text(
        config_file.read_text(encoding="utf-8") + "\npaths:\n  output: .\n", encoding="utf-8"
    )
    result = CliRunner().invoke(cli, ["build", "-p", str(site), "--clean", "--no-progress"])
    assert result.exit_code != 0
    assert config_file.exists()
    assert any((site / "content").iterdir())
    assert any((site / "templates").iterdir())


def test_clean_keeps_a_git_checkout_in_the_output(site_factory, tmp_path):
    """Output into a deploy repo (e.g. a GitHub Pages checkout) keeps its .git."""
    site = site_factory("minimal")
    deploy = tmp_path / "deploy"
    (deploy / ".git").mkdir(parents=True)
    (deploy / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (deploy / "stale.html").write_text("old", encoding="utf-8")
    generator = _generator(site, str(deploy))
    generator.clean_output()
    assert (deploy / ".git" / "HEAD").exists()
    assert not (deploy / "stale.html").exists()


def test_a_refused_output_folder_is_not_created(site_factory):
    site = site_factory("minimal")
    with pytest.raises(UnsafeOutputDirectory):
        _generator(site, "content/out")
    assert not (site / "content" / "out").exists()
