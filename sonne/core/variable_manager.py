"""
Variable management for Sonne.
Handles loading, processing, and substituting variables in templates.
"""

import copy
import csv
import importlib.machinery
import importlib.util
import json
import logging
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Optional

import yaml
from markupsafe import Markup

from sonne.script_api import ScriptHooks, running_script
from sonne.utils.build_stats import BuildStatistics
from sonne.utils.path_utils import sorted_paths

if TYPE_CHECKING:
    from PIL import Image

    from sonne.processors.image_processor import ImageProcessor

logger = logging.getLogger("sonne")


DEFAULT_VARIABLE_FILE = "sonne_variables.json"
DATA_FILE_PATTERNS = ["*.json", "*.yaml", "*.yml", "*.csv"]

# Collected from content before data scripts run; carried into fresh scopes
# so data scripts can see posts and pages.
CONTENT_VARIABLE_NAMES = ["all_blog_posts", "tags", "categories", "all_pages"]

# Global holding data files (by file name) and script variables (by name),
# visible to templates as `data` and `site.data`.
DATA_NAMESPACE = "data"

FALLBACK_SITE_TITLE = "My Sonne Site"

# Distinguishes "not configured" from a configured None in sonne_config.
_NOT_CONFIGURED = object()

# Returned by _parse_data_file for extensions it cannot read.
_UNSUPPORTED_FORMAT = object()


class VariableManager:
    """Manages variables and their substitution in templates."""

    # Derived state must never persist across builds: it is recomputed from
    # content every build, and stale copies were previously served when the
    # blog was later disabled or posts changed.
    _NEVER_PERSIST = frozenset({*CONTENT_VARIABLE_NAMES, "build_time", DATA_NAMESPACE})

    def __init__(self, config, base_dir: str):
        """Initialize variable manager.

        Args:
            config: Site configuration.
            base_dir: Base directory of the site. Defaults to the current directory.
        """
        self.config = config
        self.base_dir = base_dir or os.getcwd()
        self.variables = {"global": {}, "site": {}, "page": {}}
        self.stats: Optional[BuildStatistics] = None  # Injected by SiteGenerator

        # Provenance tracking: names set by data scripts (the only variables
        # that persist across builds when variables.preserve_prior is on),
        # and script paths already executed this load (prevents double runs).
        self._script_vars = set()
        self._executed_scripts = set()
        self._shadow_warned = set()
        # Dithers images for data scripts (script_api.dither_image); one per
        # build, created on first use.
        self._image_processor: Optional[ImageProcessor] = None

        # Jinja extensions registered by data scripts via sonne_filter /
        # sonne_global. SiteGenerator hands these to the TemplateProcessor
        # after load_variables().
        self.custom_filters = {}
        self.custom_globals = {}

        var_file = config.get("variables", "file", default=DEFAULT_VARIABLE_FILE)
        self.variable_file = os.path.join(self.base_dir, var_file or DEFAULT_VARIABLE_FILE)
        self.data_dir = self._existing_dir(config.get("paths", "data", default="data"))
        self.scripts_dir = self._existing_dir(config.get("paths", "scripts", default="scripts"))
        # Legacy flat exposure of data files and script variables next to
        # site config; `data.<name>` is the collision-free way.
        self.flatten_data = bool(config.get("variables", "flatten_data", default=False))
        # Flat name -> where it lives now ("team" -> "data.team"), for every
        # name flatten_data would expose.
        self._flat_names: dict[str, str] = {}

    def _existing_dir(self, configured_path: Optional[str]) -> Optional[str]:
        """configured_path joined to base_dir if that directory exists, else None."""
        if not configured_path:
            return None
        directory = os.path.join(self.base_dir, configured_path)
        return directory if os.path.exists(directory) else None

    def load_variables(self) -> None:
        """Load all variables from configured sources.

        In order: fresh defaults plus carried-over blog variables, site
        config, the prior variable file (when variables.preserve_prior),
        data files, data scripts, then the footer script.
        """
        self._reset_script_state()
        content_variables = self._current_content_variables()
        self.variables = self._fresh_scopes(content_variables)
        self._add_site_config()
        self._load_prior_variables()
        # Saved variables may hold stale content data (old dates, old URLs).
        self._restore_content_variables(content_variables)
        self._load_data_directory()
        self._run_data_scripts_logging_errors()
        self._run_footer_script()
        self._mirror_globals_into_site()

    def _reset_script_state(self) -> None:
        self._script_vars = set()
        self._executed_scripts = set()
        self._shadow_warned = set()
        self._flat_names = {}
        self._image_processor = None
        self.custom_filters = {}
        self.custom_globals = {}

    def _current_content_variables(self) -> dict[str, Any]:
        """Content variables already collected (posts, taxonomies, pages)."""
        global_scope = self.variables.get("global", {})
        return {name: global_scope[name] for name in CONTENT_VARIABLE_NAMES if name in global_scope}

    def _fresh_scopes(self, content_variables: dict[str, Any]) -> dict[str, dict[str, Any]]:
        now = datetime.now()
        site_scope = {
            "generator": "Sonne",
            "generator_version": self._get_version(),
            "build_time": now.isoformat(),
            "year": now.year,
            # Defaults templates rely on
            "footer": {"custom": None},
            "nav": [],
            "language": "en",
        }
        site_scope.update(content_variables)
        global_scope = {**content_variables, DATA_NAMESPACE: {}}
        return {"global": global_scope, "site": site_scope, "page": {}}

    @property
    def data(self) -> dict[str, Any]:
        """The `data` namespace: data files by file name, script variables by name."""
        return self.variables["global"].setdefault(DATA_NAMESPACE, {})

    def _get_version(self) -> str:
        """Get the current version of Sonne (single-sourced in sonne/__init__.py)."""
        import sonne

        return getattr(sonne, "__version__", "unknown")

    def _add_site_config(self) -> None:
        """Expose the site config section in site scope.

        A dict-valued title contributes its 'text' (or a fallback title);
        a footer mapping is merged into the default footer structure.
        """
        site_config = self.config.get("site", default={})
        if not isinstance(site_config, dict):
            return
        if DATA_NAMESPACE in site_config:
            logger.warning(
                f"site.{DATA_NAMESPACE} in the config hides the `{DATA_NAMESPACE}` namespace "
                "(data files and script variables) in templates; rename that config key"
            )
        site_scope = self.variables["site"]
        for key, value in site_config.items():
            if key == "title" and isinstance(value, dict):
                site_scope[key] = value.get("text", FALLBACK_SITE_TITLE)
            elif key == "footer" and isinstance(value, dict):
                site_scope["footer"].update(value)
            else:
                site_scope[key] = value

    def _load_prior_variables(self) -> None:
        """Load the variable file, only when persistence is explicitly enabled.

        By default every build starts fresh — the variable file otherwise
        becomes a self-perpetuating stale cache.
        """
        preserve_prior = self.config.get("variables", "preserve_prior", default=False)
        if not preserve_prior or not os.path.exists(self.variable_file):
            return
        try:
            self._load_variable_file()
            logger.debug(f"Loaded variables from {self.variable_file}")
        except Exception as e:
            logger.error(f"Error loading variables from {self.variable_file}: {e}")

    def _load_variable_file(self) -> None:
        """Load Sonne's own variable file into global scope.

        Unwraps the legacy ``{"var": {"data": value}}`` format that save()
        writes. Only valid for this file — user data files may legitimately
        contain a "data" key and must never be unwrapped.
        """
        data = _parse_data_file(self.variable_file)
        if data is _UNSUPPORTED_FORMAT:
            return
        if _is_legacy_wrapped(data):
            for key, wrapped in data.items():
                self._restore_saved_variable(key, wrapped.get("data"))
        else:
            self._store_data(data, Path(self.variable_file).stem, "global")

    def _restore_content_variables(self, content_variables: dict[str, Any]) -> None:
        self.variables["global"].update(content_variables)
        self.variables["site"].update(content_variables)

    def _load_data_directory(self) -> None:
        if not self.data_dir:
            return
        loaded_from: dict[str, Path] = {}
        for pattern in DATA_FILE_PATTERNS:
            for file_path in sorted_paths(Path(self.data_dir).glob(f"**/{pattern}")):
                try:
                    self._load_user_data_file(file_path, loaded_from)
                except Exception as e:
                    logger.error(f"Error loading data from {file_path}: {e}")
        logger.debug(f"Loaded data from {self.data_dir}")

    def _load_user_data_file(self, file_path: Path, loaded_from: dict[str, Path]) -> None:
        """Expose one data file as data.<file name> (and flat, when flatten_data).

        Args:
            file_path: A JSON, YAML or CSV file in the data directory.
            loaded_from: File names already loaded this build, to report clashes.
        """
        data = _parse_data_file(str(file_path))
        if data is _UNSUPPORTED_FORMAT:
            return
        name = file_path.stem
        if name in loaded_from:
            logger.warning(
                f"Data files {loaded_from[name]} and {file_path} share the name "
                f"'{name}'; data.{name} holds the later one"
            )
        loaded_from[name] = file_path
        self.data[name] = data
        if isinstance(data, dict):
            self._flat_names.update({str(key): f"data.{name}.{key}" for key in data})
        else:
            self._flat_names[name] = f"data.{name}"
        if self.flatten_data:
            self._store_data(data, name, "site")

    def names_only_under_data(self) -> dict[str, str]:
        """Names templates could use bare before the `data` namespace, and no longer can.

        Maps each to where it lives now ("team" -> "data.team"; a key of a
        mapping data file -> "data.<file>.<key>"). Empty with
        variables.flatten_data on, when the bare names still work.
        """
        return {} if self.flatten_data else dict(self._flat_names)

    def _store_data(self, data: Any, name: str, scope: str) -> None:
        """Merge a mapping into scope; store anything else (e.g. CSV rows) under name."""
        if isinstance(data, dict):
            self.variables[scope].update(data)
        else:
            self.variables[scope][name] = data

    def data_script_paths(self) -> list[Path]:
        """Data scripts that load_variables() runs, in run order.

        Every ``*.py`` directly in the scripts directory except names
        starting with an underscore.
        """
        if not self.scripts_dir:
            return []
        return [
            script_path
            for script_path in sorted_paths(Path(self.scripts_dir).glob("*.py"))
            if not script_path.name.startswith("_")
        ]

    def _run_data_scripts_logging_errors(self) -> None:
        if not self.scripts_dir:
            return
        try:
            self._run_data_scripts()
            logger.debug(f"Scripts complete. Globals: {list(self.variables['global'].keys())}")
        except Exception as e:
            logger.error(f"Error running data scripts from {self.scripts_dir}: {e}")

    def _run_data_scripts(self) -> None:
        """Run each data script; a failing script is a build error, and the rest still run.

        The scripts folder is importable while they run, so scripts can
        share code through ``scripts/_*.py`` helpers (B74); helpers are
        dropped from sys.modules afterwards, so the next build sees edits
        and another site's same-named helper is never reused.
        """
        scripts_dir = str(Path(self.scripts_dir).resolve()) if self.scripts_dir else ""
        _forget_modules_under(scripts_dir)
        # Appended, not prepended: a helper must not shadow the standard library.
        sys.path.append(scripts_dir)
        # No bytecode: a helper edited within the same second as its cached
        # .pyc (same size) would otherwise run stale, and the site's scripts
        # folder gets no __pycache__.
        wrote_bytecode = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            for script_path in self.data_script_paths():
                logger.info(f"  Script: {script_path.name}")
                self._run_script_reporting_errors(script_path)
        finally:
            sys.dont_write_bytecode = wrote_bytecode
            sys.path.remove(scripts_dir)
            # Nor may they reach the next site built in this process.
            _forget_modules_under(scripts_dir)

    def _run_script_reporting_errors(self, script_path: Path) -> None:
        try:
            self._run_timed_script(script_path)
        except SystemExit as e:
            # sys.exit() ends this script, not the build (B73).
            if e.code in (None, 0):
                logger.info(f"  {script_path.name} exited early (sys.exit)")
            else:
                self._script_error(f"Script {script_path} exited with {e.code!r}")
        except Exception as e:
            self._script_error(f"Error running script {script_path}: {e}")

    def _script_error(self, message: str) -> None:
        """Log a failed data script as a build error: its data is missing from pages."""
        logger.error(message, exc_info=logger.isEnabledFor(logging.DEBUG))
        if self.stats:
            self.stats.errors.append(message)

    def _run_timed_script(self, script_path: Path) -> None:
        started = time.perf_counter()
        self._execute_script(script_path, f"sonne_script_{script_path.stem}")
        if self.stats:
            self.stats.record_script(script_path.name, time.perf_counter() - started)
        logger.debug(f"After {script_path.name}: globals={list(self.variables['global'].keys())}")

    def _execute_script(self, script_path: Path, module_name: str) -> None:
        """Run a trusted site script as a module, with the script API active.

        The script can import the API from sonne.script_api (preferred) or
        use the same functions injected as module globals (legacy). The
        hooks are active only while this script runs.

        Scripts are trusted by design: they run with full process privileges.
        """
        self._executed_scripts.add(str(script_path.resolve()))
        spec = importlib.util.spec_from_file_location(module_name, script_path)
        # Python source files always get a SourceFileLoader.
        if spec is None or not isinstance(spec.loader, importlib.machinery.SourceFileLoader):
            raise ImportError(f"Cannot load script {script_path}")
        module = importlib.util.module_from_spec(spec)
        hooks = self._script_hooks()
        for hook_name, hook in hooks.as_globals().items():
            setattr(module, hook_name, hook)
        sys.modules[module_name] = module
        with running_script(hooks):
            spec.loader.exec_module(module)

    def script_hooks(self) -> ScriptHooks:
        """This build's script API, for script_api.active_build()."""
        return self._script_hooks()

    def _script_hooks(self) -> ScriptHooks:
        """This build's implementation of the script API (see sonne.script_api)."""

        def sonne_var(name: str, value: Any) -> None:
            if self.flatten_data:
                self._warn_if_shadowing_site_variable(name)
            self._store_script_variable(name, value)
            logger.debug(f"Variable set: {name}")

        def get_post(
            slug: Optional[str] = None, tag: Optional[str] = None
        ) -> Optional[dict[str, Any]]:
            """Get a blog post by slug, or the first post with a tag; None if not found."""
            posts = self.variables.get("global", {}).get("all_blog_posts", [])
            if not posts:
                posts = self.variables.get("site", {}).get("all_blog_posts", [])
            return _find_post(posts, slug, tag)

        # Jinja extension hooks: scripts can register real Python callables
        # usable from every template and (with content.render_jinja) every
        # content file.
        def sonne_filter(name: str, fn: Callable[..., Any]) -> None:
            self.custom_filters[name] = fn
            logger.debug(f"Jinja filter registered by script: {name}")

        def sonne_global(name: str, value: Any) -> None:
            self.custom_globals[name] = value
            logger.debug(f"Jinja global registered by script: {name}")

        def sonne_config(*keys: str, default: Any = None) -> Any:
            # Read-only for scripts: they get a copy, never the build's objects.
            value = self.config.get(*keys, default=_NOT_CONFIGURED)
            return default if value is _NOT_CONFIGURED else copy.deepcopy(value)

        def get_variable(name: str, default: Any = None) -> Any:
            # Read-only for scripts, like sonne_config: global scope first
            # (collected content, flat script variables), then site scope,
            # then the data namespace (the only home with flatten_data off).
            for scope in (self.variables.get("global", {}), self.variables.get("site", {})):
                if name in scope:
                    return copy.deepcopy(scope[name])
            if name in self.data:
                return copy.deepcopy(self.data[name])
            return default

        def dither_image(image: "Image.Image") -> "Image.Image":
            return self._script_image_processor().dither(image)

        return ScriptHooks(
            sonne_var=sonne_var,
            get_post=get_post,
            sonne_filter=sonne_filter,
            sonne_global=sonne_global,
            sonne_config=sonne_config,
            get_variable=get_variable,
            dither_image=dither_image,
        )

    def _script_image_processor(self) -> "ImageProcessor":
        """The ImageProcessor scripts dither with: one per build, made on first use."""
        if self._image_processor is None:
            # Imported here so loading core does not load the image pipeline.
            from sonne.processors.image_processor import ImageProcessor

            self._image_processor = ImageProcessor(self.config, {})
        return self._image_processor

    def _restore_saved_variable(self, name: str, value: Any) -> None:
        """Bring back a variable saved by an earlier build (variables.preserve_prior).

        It goes to data.<name> and, when flatten_data, the global scope only:
        site config keeps precedence in site scope, and it does not count as
        set by a script this build (so it is not re-saved unless a script
        sets it again, and a script setting it still gets the B18 warning).
        """
        self.data[name] = value
        self._flat_names[name] = f"data.{name}"
        if self.flatten_data:
            self.variables["global"][name] = value

    def _store_script_variable(self, name: str, value: Any) -> None:
        """Store a script variable as data.<name>, and flat too when flatten_data."""
        self.data[name] = value
        self._flat_names[name] = f"data.{name}"
        if self.flatten_data:
            self.variables["global"][name] = value
            self.variables["site"][name] = value
        self._script_vars.add(name)

    def _warn_if_shadowing_site_variable(self, name: str) -> None:
        """Warn (once per load) when a script replaces a site config/data variable.

        sonne_var writes into site scope, so a script variable named like a
        site config key or data file key silently replaced it (B18).
        Variables that scripts themselves set earlier are not reported.
        """
        if name in self._script_vars or name not in self.variables["site"]:
            return
        if name in self._shadow_warned:
            return
        self._shadow_warned.add(name)
        logger.warning(
            f"Data script variable '{name}' replaces the site variable of the same name "
            "(from site config, data files or Sonne defaults); rename one to keep both"
        )

    def _run_footer_script(self) -> None:
        """Run the first footer.py that works, and mark its footer_custom HTML-safe.

        Candidates in order: <site>/data/footer.py, <paths.data>/footer.py,
        <site>/scripts/footer.py. One already run as a data script counts as
        found without running again; one that fails falls through to the next.

        Note that this executes Python from the data folder, which otherwise
        holds only JSON/YAML/CSV. Like data scripts it is trusted site code
        (documented in README "Security"); never extend this to other files.
        """
        for footer_path in self._footer_script_candidates():
            if not os.path.exists(footer_path):
                continue
            if str(Path(footer_path).resolve()) in self._executed_scripts:
                self._mark_footer_html_safe()
                return
            try:
                self._execute_script(Path(footer_path), "sonne_script_footer")
                self._mark_footer_html_safe()
                logger.debug(f"Loaded footer script: {footer_path}")
                return
            except SystemExit as e:  # ends the footer script, not the build (B73)
                logger.error(f"Footer script {footer_path} exited with {e.code!r}")
            except Exception as e:
                logger.error(f"Error running footer script at {footer_path}: {e}")
        logger.debug("No footer.py script found")

    def _footer_script_candidates(self) -> list[str]:
        candidates = [os.path.join(self.base_dir, "data", "footer.py")]
        data_path = self.config.get("paths", "data")
        if data_path:
            candidates.append(os.path.join(self.base_dir, data_path, "footer.py"))
        candidates.append(os.path.join(self.base_dir, "scripts", "footer.py"))
        return candidates

    def _mark_footer_html_safe(self) -> None:
        """footer_custom is trusted script HTML: wrap it in Markup everywhere it lives."""
        source = self.data if "footer_custom" in self.data else self.variables["global"]
        if "footer_custom" not in source:
            return
        footer_content = Markup(source["footer_custom"])
        self._store_script_variable("footer_custom", footer_content)
        self.variables["site"]["footer"]["custom"] = footer_content

    def _mirror_globals_into_site(self) -> None:
        """Copy every global variable into site scope unless site already has it."""
        for key, value in self.variables.get("global", {}).items():
            if key not in self.variables.get("site", {}):
                self.variables["site"][key] = value

    def render_scopes(self) -> dict[str, dict[str, Any]]:
        """Variable scopes for rendering one content page.

        Globals set since load_variables() (e.g. by the blog processor) are
        mirrored into site scope first; the page scope starts empty.

        Returns:
            Mapping with 'global', 'site' and 'page' scopes.
        """
        self._mirror_globals_into_site()
        return {
            "global": self.variables.get("global", {}),
            "site": self.variables.get("site", {}),
            "page": {},
        }

    def get(self, key: str, default: Any = None, scope: Optional[str] = None) -> Any:
        """Get a variable value, optionally from a specific scope.

        Args:
            key: Variable name.
            default: Default value if variable not found.
            scope: Specific scope to search in. If None, searches all scopes.

        Returns:
            Variable value or default if not found.
        """
        if scope:
            return self.variables.get(scope, {}).get(key, default)

        for current_scope in ["page", "site", "global"]:
            if key in self.variables.get(current_scope, {}):
                return self.variables[current_scope][key]

        return default

    def get_all(self) -> dict[str, Any]:
        """Get all variables merged into a single dictionary.

        Returns:
            Dictionary containing all variables; page beats site beats global.
        """
        result = {}
        result.update(self.variables.get("global", {}))
        result.update(self.variables.get("site", {}))
        result.update(self.variables.get("page", {}))
        return result

    def set(self, key: str, value: Any, scope: str = "site") -> None:
        """Set a variable value in the specified scope.

        ``footer_custom`` containing HTML is marked safe, and a global
        ``footer_custom`` is also mirrored to ``site.footer.custom``.

        Args:
            key: Variable name.
            value: Variable value.
            scope: Variable scope ('global', 'site', or 'page').
        """
        if scope not in self.variables:
            self.variables[scope] = {}

        if key == "footer_custom" and _looks_like_html(value):
            value = Markup(value)

        logger.debug(f"Setting variable {key} in scope {scope}")
        self.variables[scope][key] = value

        if key == "footer_custom" and scope == "global":
            self.variables.setdefault("site", {}).setdefault("footer", {})["custom"] = value

    def set_page_variables(self, variables: dict[str, Any]) -> None:
        """Set page-level variables.

        Args:
            variables: Dictionary of page variables.
        """
        self.variables["page"] = variables

    def save(self) -> None:
        """Persist script-produced variables to the variable file.

        Does nothing unless ``variables.preserve_prior`` is enabled. Only
        variables set via ``sonne_var`` in data scripts are written — derived
        state (posts, taxonomies, generator info) is always excluded.
        """
        if not self.config.get("variables", "preserve_prior", default=False):
            logger.debug("variables.preserve_prior disabled; not saving variable file")
            return

        try:
            self._write_variable_file()
            logger.debug(f"Saved variables to {self.variable_file}")
        except Exception as e:
            logger.error(f"Error saving variables: {e}")

    def _write_variable_file(self) -> None:
        os.makedirs(os.path.dirname(os.path.abspath(self.variable_file)), exist_ok=True)
        # Keep the {"var": {"data": ...}} format for backward compatibility
        saved_at = datetime.now().isoformat()
        wrapped = {
            key: {"data": str(value) if hasattr(value, "__html__") else value, "datetime": saved_at}
            for key, value in self.data.items()
            if self._is_persistable(key)
        }
        with open(self.variable_file, "w", encoding="utf-8") as f:
            json.dump(wrapped, f, indent=2, default=str)

    def _is_persistable(self, key: str) -> bool:
        return (
            key in self._script_vars
            and key not in self._NEVER_PERSIST
            and not key.startswith("generator")
        )


def _forget_modules_under(directory: str) -> None:
    """Drop imported modules whose file is inside directory (script helpers)."""
    if not directory:
        return
    for name, module in list(sys.modules.items()):
        module_file = getattr(module, "__file__", None)
        if module_file and os.path.dirname(os.path.abspath(module_file)) == directory:
            del sys.modules[name]


def _parse_data_file(file_path: str) -> Any:
    """Parse a JSON, YAML or CSV file (CSV as a list of row dicts).

    Returns:
        The parsed data, or _UNSUPPORTED_FORMAT (after a warning) for any
        other extension.
    """
    ext = Path(file_path).suffix.lower()
    # utf-8-sig: Excel's "CSV UTF-8" export and Windows editors add a byte
    # order mark, which would otherwise end up in the first column's name.
    with open(file_path, encoding="utf-8-sig") as f:
        if ext == ".json":
            return json.load(f)
        if ext in (".yaml", ".yml"):
            return yaml.safe_load(f)
        if ext == ".csv":
            return list(csv.DictReader(f))
    logger.warning(f"Unsupported data file format: {ext}")
    return _UNSUPPORTED_FORMAT


def _is_legacy_wrapped(data: Any) -> bool:
    """Whether data is the non-empty {"var": {"data": value, ...}} save format."""
    return (
        isinstance(data, dict)
        and bool(data)
        and all(isinstance(value, dict) and "data" in value for value in data.values())
    )


def _find_post(posts: list[dict], slug: Optional[str], tag: Optional[str]) -> Optional[dict]:
    """The post with this slug, else (when no slug is given) the first with this tag."""
    if slug:
        return next((post for post in posts if post.get("slug") == slug), None)
    if tag:
        return next((post for post in posts if tag in post.get("tags", [])), None)
    return None


def _looks_like_html(value: Any) -> bool:
    return isinstance(value, str) and "<" in value and ">" in value
