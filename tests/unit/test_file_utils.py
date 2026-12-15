"""Static file copying."""

import os
import stat
import sys
from pathlib import Path

import pytest

from sonne.utils.file_utils import copy_static_files


def make_static_tree(static_dir):
    for rel_path in [
        "css/site.css",
        "images/a.png",
        ".well-known/security.txt",
        ".nojekyll",
        ".git/HEAD",
        ".DS_Store",
        "css/._site.css",
        "robots.txt",
    ]:
        path = static_dir / rel_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rel_path, encoding="utf-8")
    # A build always creates the output root before copying static files
    (static_dir.parent / "out").mkdir()


def copied_files(output_dir):
    return sorted(
        p.relative_to(output_dir).as_posix() for p in output_dir.rglob("*") if p.is_file()
    )


class TestCopyStaticFiles:
    def test_copies_everything_but_vcs_and_os_clutter(self, tmp_path):
        """B107: .well-known/ and .nojekyll are for the web server; .git and .DS_Store are not."""
        make_static_tree(tmp_path / "static")

        written = copy_static_files(str(tmp_path / "static"), str(tmp_path / "out"))

        expected = [
            ".nojekyll",
            ".well-known/security.txt",
            "css/site.css",
            "images/a.png",
            "robots.txt",
        ]
        assert copied_files(tmp_path / "out") == expected
        assert sorted(Path(w).relative_to(tmp_path / "out").as_posix() for w in written) == expected

    def test_copies_are_writable(self, tmp_path):
        """B108: read-only sources made read-only outputs the next build could not replace."""
        make_static_tree(tmp_path / "static")
        source = tmp_path / "static" / "robots.txt"
        source.chmod(stat.S_IREAD)
        try:
            copy_static_files(str(tmp_path / "static"), str(tmp_path / "out"))
            source.chmod(stat.S_IREAD | stat.S_IWRITE)
            source.write_text("changed", encoding="utf-8")
            source.chmod(stat.S_IREAD)
            copy_static_files(str(tmp_path / "static"), str(tmp_path / "out"))
        finally:
            source.chmod(stat.S_IREAD | stat.S_IWRITE)
        assert (tmp_path / "out" / "robots.txt").read_text(encoding="utf-8") == "changed"

    @pytest.mark.skipif(not hasattr(os, "symlink") or sys.platform == "win32", reason="symlinks")
    def test_follows_linked_folders_once(self, tmp_path):
        make_static_tree(tmp_path / "static")
        shared = tmp_path / "shared"
        (shared / "fonts").mkdir(parents=True)
        (shared / "fonts" / "a.woff2").write_text("font", encoding="utf-8")
        (tmp_path / "static" / "assets").symlink_to(shared, target_is_directory=True)
        (shared / "loop").symlink_to(tmp_path / "static", target_is_directory=True)

        copy_static_files(str(tmp_path / "static"), str(tmp_path / "out"))

        assert (tmp_path / "out" / "assets" / "fonts" / "a.woff2").exists()

    def test_skip_predicate_leaves_accepted_files_uncopied(self, tmp_path):
        make_static_tree(tmp_path / "static")

        copy_static_files(
            str(tmp_path / "static"),
            str(tmp_path / "out"),
            skip=lambda source: source.endswith(".png"),
        )

        assert "images/a.png" not in copied_files(tmp_path / "out")
