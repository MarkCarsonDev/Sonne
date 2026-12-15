"""
File utility functions for Sonne.
Provides utilities for file operations like copying, ensuring directories exist, etc.
"""

import glob
import logging
import os
import shutil
import stat
from typing import Callable, Optional, Union

logger = logging.getLogger("sonne")

PACKAGE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE_STATIC_DIR = os.path.join(PACKAGE_DIR, "static")
BUNDLED_MINIMAL_STATIC_DIR = os.path.join(PACKAGE_DIR, "templates", "minimal", "static")

# Core (package) assets: output subdirectory -> filename pattern.
CORE_ASSET_PATTERNS = {"css": "*.css", "js": "*.js"}

# What the static copy leaves behind: version-control and OS clutter. Other
# dot-files are published: .well-known/, .nojekyll and .htaccess are meant
# for the web server (B107).
UNPUBLISHED_STATIC_NAMES = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        ".bzr",
        ".gitignore",
        ".gitkeep",
        ".gitattributes",
        ".DS_Store",
        "Thumbs.db",
        "desktop.ini",
    }
)


def copy_file(source: str, destination: str) -> None:
    """Copy a file's bytes; the copy is writable, whatever the source's mode.

    shutil.copy2 carried read-only modes over, so the next build could not
    overwrite its own output (B108). A read-only file already at the
    destination is made writable first.

    Raises:
        OSError: When the file cannot be copied.
    """
    try:
        shutil.copyfile(source, destination)
    except PermissionError:
        if not os.path.isfile(destination):
            raise
        os.chmod(destination, stat.S_IREAD | stat.S_IWRITE)
        shutil.copyfile(source, destination)


def ensure_dir(directory: Union[str, "os.PathLike[str]"]) -> None:
    """Ensure a directory exists, creating it if necessary.

    Args:
        directory: Path to the directory.
    """
    os.makedirs(directory, exist_ok=True)


def copy_core_static_files(output_dir: str) -> None:
    """Copy the package's own CSS/JS (the dithering assets) to the output directory.

    Args:
        output_dir: Output directory path.
    """
    if not os.path.exists(CORE_STATIC_DIR):
        return
    for subdir, pattern in CORE_ASSET_PATTERNS.items():
        destination = os.path.join(output_dir, subdir)
        os.makedirs(destination, exist_ok=True)
        for asset in glob.glob(os.path.join(CORE_STATIC_DIR, subdir, pattern)):
            copy_file(asset, os.path.join(destination, os.path.basename(asset)))
    logger.debug(f"Copied core static files to {output_dir}")


def copy_static_files(
    static_dir: Optional[str], output_dir: str, skip: Optional[Callable[[str], bool]] = None
) -> list[str]:
    """Copy static files to the output directory, leaving out VCS and OS clutter.

    Dot-files other than UNPUBLISHED_STATIC_NAMES are copied, and folders
    that are symbolic links are followed (each real folder once).

    A missing static directory only warns: SiteGenerator then falls back to
    the template's static files (copy_template_static_files), and emits the
    package's dithering assets only when dithering is enabled. A file that
    fails to copy is logged and skipped.

    Args:
        static_dir: Path to the static directory.
        output_dir: Path to the output directory.
        skip: Optional predicate on a source file path; files it accepts are
            not copied (e.g. ImageProcessor.owns_static_file, whose outputs
            the image pipeline writes).

    Returns:
        The output files written.
    """
    if not static_dir or not os.path.exists(static_dir):
        logger.warning(f"Static directory does not exist or is not specified: {static_dir}")
        return []

    copied = []
    seen_folders = set()
    for root, dirs, files in os.walk(static_dir, followlinks=True):
        real_root = os.path.realpath(root)
        if real_root in seen_folders:  # a link back up the tree
            dirs[:] = []
            continue
        seen_folders.add(real_root)
        dirs[:] = sorted(d for d in dirs if not _is_unpublished(d))
        rel_path = os.path.relpath(root, static_dir)
        if rel_path != ".":
            ensure_dir(os.path.join(output_dir, rel_path))
        for filename in sorted(files):
            source_file = os.path.join(root, filename)
            if _is_unpublished(filename) or (skip and skip(source_file)):
                continue
            dest_file = os.path.join(output_dir, rel_path, filename)
            if _copy_static_file(source_file, dest_file):
                copied.append(dest_file)
    return copied


def _is_unpublished(name: str) -> bool:
    """VCS or OS clutter: never part of the site. "._x" files are macOS resource forks."""
    return name in UNPUBLISHED_STATIC_NAMES or name.startswith("._")


def _copy_static_file(source_file: str, dest_file: str) -> bool:
    try:
        copy_file(source_file, dest_file)
        logger.debug(f"Copied static file: {source_file} -> {dest_file}")
        return True
    except Exception as e:
        logger.error(f"Error copying static file {source_file}: {e}")
        return False


def copy_template_static_files(base_dir: str, output_dir: str) -> list[str]:
    """Copy the first template static directory found to the output directory.

    Candidates in order: <site>/templates/static,
    <site>/templates/minimal/static, then the bundled minimal template's.

    Args:
        base_dir: Base directory of the site.
        output_dir: Path to the output directory.

    Returns:
        The output files written.
    """
    candidates = [
        os.path.join(base_dir, "templates", "static"),
        os.path.join(base_dir, "templates", "minimal", "static"),
        BUNDLED_MINIMAL_STATIC_DIR,
    ]
    static_dir = next((candidate for candidate in candidates if os.path.exists(candidate)), None)
    if static_dir is None:
        logger.warning("No template static directory found. Some CSS/JS files may be missing.")
        return []

    logger.info(f"Found template static directory: {static_dir}")
    return copy_static_files(static_dir, output_dir)
