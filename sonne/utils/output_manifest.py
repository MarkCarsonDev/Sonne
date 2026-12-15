"""Which output files the last build rendered, so the next one can remove leftovers.

A page whose source was deleted, a post turned back into a draft, or a tag
no post uses any more would otherwise stay in the output folder, and be
deployed, until a ``sonne build --clean``.
"""

import json
import logging
import os
from pathlib import Path
from typing import Optional

from sonne.utils.path_utils import validate_path_within_root

logger = logging.getLogger("sonne")

MANIFEST_FILENAME = "rendered_outputs.json"
MANIFEST_VERSION = 1


class OutputManifest:
    """The files one build renders: pages, posts, listing pages, feeds, post images.

    Files the static copy and the image pipeline write are not tracked:
    their sources are folders the author manages directly.
    """

    def __init__(self, output_dir: str, cache_dir: Optional[str]):
        """Start an empty manifest for a build.

        Args:
            output_dir: The output folder (absolute).
            cache_dir: Where the manifest is kept between builds; None to
                keep no manifest (nothing is then ever removed).
        """
        self.output_dir = os.path.abspath(output_dir)
        self.path = os.path.join(cache_dir, MANIFEST_FILENAME) if cache_dir else None
        self._rendered: set[str] = set()
        self._sources: dict[str, str] = {}  # output key -> what rendered it
        # Files written this build but not rendered (the static copy): never
        # stale, even where a page used to be (B109).
        self._kept: set[str] = set()

    def keep(self, output_path: str) -> None:
        """Note that this build wrote output_path some other way: it must not be removed."""
        self._kept.add(self._key(output_path))

    def record(self, output_path: str, source: Optional[str] = None) -> None:
        """Note that this build rendered output_path.

        Args:
            output_path: The file written.
            source: What it was rendered from (a file, "the blog index", ...).
                When a different source already wrote the same file, the
                build warns: the later one has replaced it (B104).
        """
        key = self._key(output_path)
        self._rendered.add(key)
        if source is None:
            return
        prior_source = self._sources.get(key)
        if prior_source and prior_source != source:
            logger.warning(
                f"Page outputs collide: '{source}' and '{prior_source}' "
                f"both write to {output_path} — the later one wins"
            )
        self._sources[key] = source

    def rendered_files(self) -> list[str]:
        """The files this build rendered so far, as absolute paths, sorted."""
        return [os.path.join(self.output_dir, *key.split("/")) for key in sorted(self._rendered)]

    def remove_stale(self) -> list[str]:
        """Delete files the previous build rendered and this one did not, then save.

        Only files inside the output folder are touched, and only when the
        previous build wrote to the same output folder. Folders left empty
        are removed too.

        Returns:
            The output-relative paths that were removed.
        """
        if self.path is None:
            return []
        removed = []
        # Case-insensitively: on Windows and macOS, About/ and about/ are one
        # folder, and removing "About/index.html" would delete the page just
        # written as "about/index.html" (B110).
        current = {key.casefold() for key in self._rendered | self._kept}
        for key in sorted(self._previous() - self._rendered):
            if key.casefold() in current:
                continue
            target = os.path.join(self.output_dir, *key.split("/"))
            if not validate_path_within_root(target, self.output_dir):
                continue
            try:
                if os.path.isfile(target):
                    os.remove(target)
                    removed.append(key)
                    self._remove_empty_parents(os.path.dirname(target))
            except OSError as e:
                logger.error(f"Could not remove stale output {target}: {e}")
        for key in removed:
            logger.info(f"Removed stale output: {key}")
        self._save()
        return removed

    def _key(self, output_path: str) -> str:
        return Path(os.path.relpath(os.path.abspath(output_path), self.output_dir)).as_posix()

    def _previous(self) -> set[str]:
        if self.path is None or not os.path.exists(self.path):
            return set()
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError) as e:
            logger.warning(f"Ignoring unreadable output manifest {self.path}: {e}")
            return set()
        if (
            not isinstance(data, dict)
            or data.get("version") != MANIFEST_VERSION
            or data.get("output_dir") != self.output_dir
            or not isinstance(data.get("files"), list)
        ):
            return set()
        return {str(key) for key in data["files"]}

    def _save(self) -> None:
        if self.path is None:
            return
        data = {
            "version": MANIFEST_VERSION,
            "output_dir": self.output_dir,
            "files": sorted(self._rendered),
        }
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
        except OSError as e:
            logger.error(f"Could not save output manifest {self.path}: {e}")

    def _remove_empty_parents(self, directory: str) -> None:
        """Remove directory and its parents while empty, stopping at the output folder."""
        current = Path(directory)
        root = Path(self.output_dir)
        while current != root and root in current.parents:
            try:
                current.rmdir()
            except OSError:
                return  # not empty (or not removable): stop here
            current = current.parent
