"""
Configuration management for Sonne.
Supports multiple configuration formats and provides validation.
"""

import copy
import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit, urlunsplit

import yaml

from sonne.core.deprecations import apply_config_deprecations
from sonne.utils.path_utils import URL_SCHEME, find_config_file, split_url_suffix
from sonne.utils.url_pattern import expand_url_pattern

logger = logging.getLogger("sonne")

# Default configuration settings
DEFAULT_CONFIG = {
    "site": {
        "title": "My Sonne Site",
        "base_url": "http://localhost",
        "description": "A site built with Sonne",
        "author": "Sonne User",
        "keywords": [],
        "language": "en",
    },
    "paths": {
        "content": "content",
        "output": "output",
        "static": "static",
        "templates": "templates",
        "data": "data",
        "cache": ".cache",
        "scripts": "scripts",
    },
    "blog": {
        "enabled": True,
        "directory": "blog",
        "template": "blog_post.html",
        "list_template": "blog_list.html",
        "posts_per_page": 10,
        "excerpt_length": 200,
        "url_pattern": "{year}/{month}/{day}/{slug}",
        "include_drafts": False,
        "taxonomies": {
            "tags": {
                "enabled": True,
                "template": "tag.html",
                "list_template": "tags.html",
            },
            "categories": {
                "enabled": True,
                "template": "category.html",
                "list_template": "categories.html",
            },
        },
        "rss": {
            "enabled": True,
            "path": "feed.xml",
            "max_items": 20,
            "full_content": True,
        },
        "date_archives": True,
        "archive_template": "archive.html",
    },
    "images": {
        "dither": True,
        "optimize": True,
        "formats": ["webp", "png"],
        "sizes": [1200, 800, 400],
        "lazy_loading": True,
        "only_used": False,
        "parallel": True,
        "parallel_workers": 0,  # 0 = auto (min(4, cpu_count))
        "dither_method": "bayer",
        "dither_colors": 4,
        "dither_formats": ["webp"],
        # dither_sizes is deliberately absent: when unset, dithered variants
        # are made at the smallest of images.sizes, which a fixed default
        # here could not express.
        "dither_cover_images": True,
        "blog_original_max_width": 1600,
        "blog_dithered_max_width": 400,
        "webp_method": 0,  # WebP encoder effort for dithered saves (0 = fastest)
        "webp_method_original": 4,
    },
    "variables": {
        "file": "sonne_variables.json",
        "preserve_prior": False,
        # Data files and script variables live under `data.<name>`. True
        # also exposes them flat, next to site config (legacy: names can
        # then replace site config).
        "flatten_data": False,
    },
    "content": {
        # Render content files (markdown/HTML pages and posts) through Jinja
        # before markdown conversion. Off by default so literal {{ }} in
        # content (code samples) can never break by surprise; a per-file
        # front matter key `jinja: true|false` overrides this either way.
        "render_jinja": False,
        # Obsidian-style [[page|text]] links and ![[image.jpg|alt]] embeds.
        # Off by default so `[[` in existing content keeps its meaning.
        "wikilinks": False,
    },
    "url_style": {
        "prod": "clean",
        "dev": "directory",
    },
    "serve": {
        "host": "localhost",
        "port": 8000,
    },
    "environment": "prod",
    "build": {
        "show_page_size": False,
        # Check generated pages for machine-detectable WCAG failures:
        # "warn" reports them, "error" also fails the build, "off" skips.
        "accessibility_checks": "warn",
    },
}


YAML_EXTENSIONS = (".yaml", ".yml")
JSON_EXTENSIONS = (".json", ".config")

DEFAULT_URL_STYLE = "clean"
ACCESSIBILITY_CHECK_MODES = ("warn", "error", "off")
MAX_PORT = 65535
DEFAULT_BLOG_DIRECTORY = DEFAULT_CONFIG["blog"]["directory"]
# Sections that may also be given as one scalar: url_style: clean (one
# style for every environment) and blog.rss: false (feed on/off).
SCALARS_ALLOWED_FOR_SECTION = {("url_style",): str, ("blog", "rss"): bool}


class ConfigError(Exception):
    """The site's config file exists but cannot be read or is not a mapping."""


class Config:
    """Configuration management for Sonne."""

    def __init__(self, config_path: Optional[str] = None, base_dir: Optional[str] = None):
        """Initialize configuration with optional path to config file.

        Args:
            config_path: Path to configuration file. If None, looks for default locations.
            base_dir: Base directory to search for config files. If None, uses current directory.
        """
        self.base_dir = base_dir or os.getcwd()
        self.config_path = config_path or self._find_config()
        self.config: dict[str, Any] = self._load_config()

    def _find_config(self) -> Optional[str]:
        """Search the base directory, then its parents, for a config file.

        Returns:
            Path to the first config file found, or None.
        """
        found = find_config_file(self.base_dir)
        if found is None:
            logger.info("No configuration file found, using defaults")
            return None
        config_path, level = found
        if level == 0:
            logger.info(f"Found configuration file at {config_path}")
        else:
            # Adopting a config from a parent directory is easy to do by
            # accident (e.g. running from a subfolder of another Sonne
            # project) — be loud about it.
            logger.warning(
                f"Using configuration from a parent directory: "
                f"{config_path} (searched from {os.path.abspath(self.base_dir)})"
            )
        return config_path

    def _load_config(self) -> dict[str, Any]:
        """Load configuration from file and merge with defaults.

        Returns:
            Complete configuration dictionary.

        Raises:
            ConfigError: The file cannot be read or parsed, or holds something
                other than a mapping. Building with the defaults instead would
                publish a placeholder site and report success.
        """
        config = copy.deepcopy(DEFAULT_CONFIG)
        if not self.config_path:
            return config

        try:
            self._merge_user_config(config, self.config_path)
        except (OSError, UnicodeDecodeError, ValueError, yaml.YAMLError) as e:
            raise ConfigError(f"Cannot read configuration file {self.config_path}: {e}") from e
        return config

    def _merge_user_config(self, config: dict[str, Any], config_path: str) -> None:
        ext = Path(config_path).suffix.lower()
        if ext not in YAML_EXTENSIONS + JSON_EXTENSIONS:
            # Building with the defaults would publish a placeholder site (B76).
            supported = ", ".join(YAML_EXTENSIONS + JSON_EXTENSIONS)
            raise ConfigError(
                f"Unsupported config file format '{ext or Path(config_path).name}' for "
                f"{config_path}; use one of {supported}"
            )

        # utf-8-sig: a byte order mark (common from Windows editors) is not content.
        with open(config_path, encoding="utf-8-sig") as f:
            user_config = yaml.safe_load(f) if ext in YAML_EXTENSIONS else json.load(f)

        if isinstance(user_config, dict):
            apply_config_deprecations(user_config)
            _deep_merge(user_config, config)
        elif user_config is not None:
            raise ConfigError(
                f"Configuration file {config_path} must be a mapping of settings, "
                f"not {type(user_config).__name__}"
            )
        logger.debug(f"Loaded configuration from {config_path}")

    def get(self, *keys: str, default: Any = None) -> Any:
        """Get configuration value using dot notation or nested keys.

        Args:
            *keys: Key path to the desired configuration value.
            default: Default value if key is not found.

        Returns:
            Configuration value or default if not found.
        """
        if not keys:
            return default

        current = self.config
        for key in keys:
            if not isinstance(current, dict) or key not in current:
                return default
            current = current[key]
        return current

    def set(self, *keys: str, value: Any = None) -> None:
        """Set configuration value using dot notation or nested keys.

        Intermediate keys that are missing or not mappings become empty dicts.

        Args:
            *keys: Key path to the configuration value to set.
            value: Value to set.
        """
        if not keys:
            return

        current = self.config
        for key in keys[:-1]:
            if not isinstance(current.get(key), dict):
                current[key] = {}
            current = current[key]
        current[keys[-1]] = value

    def save(self, path: Optional[str] = None) -> None:
        """Save configuration to file.

        Args:
            path: Path to save configuration to. If None, uses current config path.
        """
        save_path = path or self.config_path
        if not save_path:
            logger.warning("No configuration path specified, not saving")
            return

        try:
            self._write(save_path)
        except Exception as e:
            logger.error(f"Error saving configuration: {e}")

    def _write(self, save_path: str) -> None:
        ext = Path(save_path).suffix.lower()
        if ext not in YAML_EXTENSIONS + JSON_EXTENSIONS:
            logger.warning(f"Unsupported config format for saving: {ext}")
            return

        os.makedirs(os.path.dirname(os.path.abspath(save_path)), exist_ok=True)
        with open(save_path, "w", encoding="utf-8") as f:
            if ext in YAML_EXTENSIONS:
                yaml.dump(self.config, f, default_flow_style=False, sort_keys=False)
            else:
                json.dump(self.config, f, indent=2)

        logger.debug(f"Configuration saved to {save_path}")

    def normalize_paths(self, base_dir: str) -> dict[str, str]:
        """Normalize all path configurations to absolute paths (nothing is created).

        Args:
            base_dir: Base directory to resolve relative paths against.

        Returns:
            Dictionary of normalized paths (keys with empty values omitted).
        """
        paths = {}
        for key, value in self.get("paths").items():
            if not value:
                continue
            full_path = (
                value if os.path.isabs(value) else os.path.abspath(os.path.join(base_dir, value))
            )
            paths[key] = full_path
        return paths

    def validate(self) -> list[str]:
        """Validate the configuration and return a list of warnings/errors.

        Returns:
            List of validation messages. Empty list means configuration is valid.
        """
        return (
            self._shape_problems()
            + self._site_problems()
            + self._path_problems()
            + self._image_problems()
            + self._blog_problems()
            + self._serve_problems()
            + self._environment_problems()
            + self._accessibility_problems()
        )

    def _shape_problems(self) -> list[str]:
        """Report settings given a scalar where a mapping (section) belongs.

        Such a value replaces the whole default section when merged, and
        every key inside it silently falls back to its default.
        """
        return [
            f"{'.'.join(keys)} should be a mapping (got {value!r})"
            for keys, value in _scalars_in_place_of_sections(self.config, DEFAULT_CONFIG)
            if not isinstance(value, SCALARS_ALLOWED_FOR_SECTION.get(keys, ()))
        ]

    def _site_problems(self) -> list[str]:
        site_config = self.get("site")
        if not site_config:
            return ["Missing 'site' configuration section"]
        if not isinstance(site_config, dict):
            return []  # reported by _shape_problems
        problems = []
        if not site_config.get("title"):
            problems.append("Site title is not set")
        language = site_config.get("language", "en")
        if not isinstance(language, str) or not language.strip():
            # YAML 1.1 reads `language: no` (Norwegian) as false (B78).
            problems.append(
                f"site.language must be a language tag such as 'en' (got {language!r}); "
                'quote it in YAML: language: "no"'
            )
        base_url = site_config.get("base_url")
        if not base_url:
            problems.append("Site base_url is not set")
        elif isinstance(base_url, str):
            problems += _base_url_path_problems(base_url)
        return problems

    def _path_problems(self) -> list[str]:
        paths = self.get("paths")
        if not paths:
            return ["Missing 'paths' configuration section"]
        if not isinstance(paths, dict):
            return []  # reported by _shape_problems
        return [
            f"Required path '{path_key}' is not set"
            for path_key in ["content", "output", "templates"]
            if not paths.get(path_key)
        ]

    def _image_problems(self) -> list[str]:
        images = self.get("images")
        if not isinstance(images, dict):
            return []
        problems = []
        formats = images.get("formats", [])
        if formats and not isinstance(formats, list):
            problems.append("images.formats should be a list")
        sizes = images.get("sizes", [])
        if sizes and not isinstance(sizes, list):
            problems.append("images.sizes should be a list")
        elif sizes and not all(isinstance(size, int) and size > 0 for size in sizes):
            problems.append("images.sizes should contain only positive integers")
        return problems

    def _blog_problems(self) -> list[str]:
        blog = self.get("blog")
        if not isinstance(blog, dict) or not blog.get("enabled"):
            return []
        problems = []
        if not blog.get("directory"):
            problems.append(f"blog.directory is empty; using '{DEFAULT_BLOG_DIRECTORY}'")
        if not blog.get("template"):
            problems.append("Blog is enabled but template is not set")
        url_pattern = blog.get("url_pattern")
        if url_pattern:
            try:
                expand_url_pattern(str(url_pattern), datetime(2025, 1, 2), "a-post")
            except (KeyError, IndexError, ValueError) as e:
                problems.append(
                    f"blog.url_pattern {url_pattern!r} is invalid ({e!r}); use the "
                    "placeholders {year}, {month}, {day} and {slug}"
                )
        posts_per_page = blog.get("posts_per_page", 10)
        if not _is_strict_int(posts_per_page) or posts_per_page < 1:
            problems.append("blog.posts_per_page must be a positive integer")
        return problems

    def _serve_problems(self) -> list[str]:
        port = self.get("serve", "port")
        if port is not None and (not _is_strict_int(port) or not 0 <= port <= MAX_PORT):
            return [f"serve.port must be an integer between 0 and {MAX_PORT}"]
        return []

    def _environment_problems(self) -> list[str]:
        environment = self.get("environment", default="prod")
        url_style = self.get("url_style")
        if isinstance(url_style, dict) and environment not in url_style:
            return [
                f"environment '{environment}' has no url_style entry; "
                f"the '{DEFAULT_URL_STYLE}' URL style will be used"
            ]
        return []

    def _accessibility_problems(self) -> list[str]:
        mode = self.get("build", "accessibility_checks")
        if mode in ACCESSIBILITY_CHECK_MODES:
            return []
        allowed = ", ".join(repr(choice) for choice in ACCESSIBILITY_CHECK_MODES)
        return [f"build.accessibility_checks must be one of {allowed} (got {mode!r}); using 'warn'"]

    def accessibility_check_mode(self) -> str:
        """build.accessibility_checks: 'warn', 'error' or 'off' ('warn' if invalid)."""
        mode = self.get("build", "accessibility_checks")
        return mode if mode in ACCESSIBILITY_CHECK_MODES else "warn"

    def blog_directory(self) -> str:
        """The blog's folder, relative to paths.content (and to the output root).

        A missing, null, empty or non-string blog.directory means the
        default 'blog'; slashes of either kind separate folders, and
        surrounding ones are dropped ('writing\\posts/' -> 'writing/posts').
        Every component resolves the directory through this one method.
        """
        configured = self.get("blog", "directory")
        if not isinstance(configured, str):
            return DEFAULT_BLOG_DIRECTORY
        # Either separator, as written on any platform (B77): writing\posts
        # and /writing/posts/ both mean writing/posts.
        parts = [part.strip() for part in re.split(r"[/\\]+", configured)]
        normalized = "/".join(part for part in parts if part)
        return normalized or DEFAULT_BLOG_DIRECTORY

    def get_url_style(self) -> str:
        """Get the URL style based on configuration and environment.

        url_style may be a single style or a mapping of environment to style;
        an environment missing from the mapping, or no setting, means 'clean'.

        Returns:
            One of 'clean', 'html', or 'directory'.
        """
        url_style = self.get("url_style")
        environment = self.get("environment", default="prod")
        logger.debug(f"URL style from config: {url_style}, Environment: {environment}")

        if isinstance(url_style, str):
            return url_style
        if isinstance(url_style, dict):
            style = url_style.get(environment, DEFAULT_URL_STYLE)
            logger.debug(f"Using URL style '{style}' for environment '{environment}'")
            return style

        logger.debug("Using default URL style 'clean'")
        return DEFAULT_URL_STYLE

    def format_url(self, url: str) -> str:
        """Format a URL based on the current URL style configuration.

        URLs with a scheme (https:, mailto:, ...), protocol-relative URLs,
        bare fragments and paths already ending in .html/.htm are returned
        unchanged. Otherwise the style applies to the path and any ?query or
        #fragment stays at the end: 'html' appends .html (index.html after a
        trailing slash), 'directory' ensures a trailing slash, 'clean' strips
        one (except '/').

        Args:
            url: The URL to format (e.g. '/about')

        Returns:
            Formatted URL according to the current URL style.
        """
        path, suffix = split_url_suffix(url)
        if not path or url.startswith("//") or URL_SCHEME.match(url):
            return url
        if path.endswith((".html", ".htm")):
            return url

        url_style = self.get_url_style()
        logger.debug(f"Formatting URL '{url}' with style '{url_style}'")
        return _styled_path(path, url_style) + suffix


def _base_url_path_problems(base_url: str) -> list[str]:
    """B64: a base_url below the domain root (GitHub project pages: /repo/).

    Templates and Sonne link from the domain root (/css/style.css), so such
    a site's links break; say so until subpath hosting is supported.
    """
    parsed = urlsplit(base_url)
    if not parsed.netloc or parsed.path.strip("/") == "":
        return []
    root = urlunsplit((parsed.scheme, parsed.netloc, "/", "", ""))
    return [
        f"site.base_url has a path ({parsed.path}), but Sonne's links start at the "
        f"domain root: serve the site at {root} or links will break"
    ]


def _styled_path(path: str, url_style: str) -> str:
    """A site path in the given URL style (see Config.format_url)."""
    if url_style == "html":
        return f"{path}index.html" if path.endswith("/") else f"{path}.html"
    if url_style == "directory":
        return path if path.endswith("/") else f"{path}/"
    if path.endswith("/") and path != "/":
        return path[:-1]
    return path


def _scalars_in_place_of_sections(
    config: dict[str, Any], defaults: dict[str, Any], prefix: tuple[str, ...] = ()
) -> list[tuple[tuple[str, ...], Any]]:
    """(key path, value) wherever config has a non-mapping for a non-empty default section.

    A null value is not reported here: it reads as an absent section.
    """
    found = []
    for key, default in defaults.items():
        if not (isinstance(default, dict) and default) or key not in config:
            continue
        value = config[key]
        if isinstance(value, dict):
            found += _scalars_in_place_of_sections(value, default, (*prefix, key))
        elif value is not None:
            found.append(((*prefix, key), value))
    return found


def _deep_merge(source: dict[str, Any], destination: dict[str, Any]) -> None:
    """Recursively merge source dictionary into destination.

    Nested dicts are merged; lists and scalars from source replace the
    destination value outright (a user setting `images.formats: [png]`
    means exactly that list, not an extension of the default).

    Args:
        source: Source dictionary with new values.
        destination: Destination dictionary to update.
    """
    for key, value in source.items():
        if key in destination and isinstance(destination[key], dict) and isinstance(value, dict):
            _deep_merge(value, destination[key])
        else:
            destination[key] = value


def _is_strict_int(value: Any) -> bool:
    """An int that is not a bool (YAML `true` would otherwise pass as 1)."""
    return isinstance(value, int) and not isinstance(value, bool)
