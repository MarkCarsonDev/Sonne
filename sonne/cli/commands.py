"""
Command-line interface for Sonne static site generator.
Provides commands for creating, building, and serving static sites.
"""

import functools
import http.server
import json
import logging
import os
import re
import socketserver
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from shutil import copytree, ignore_patterns
from typing import Callable, Optional

import click
import yaml
from rich.console import Console
from rich.markup import escape as markup_escape
from rich.panel import Panel
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer
from watchdog.observers.api import BaseObserver

from sonne.cli.migrate import MigrationPlan, plan_migration, write_migration
from sonne.core.config import Config
from sonne.core.site_generator import SiteGenerator
from sonne.utils.path_utils import (
    CONFIG_FILENAMES,
    config_file_in,
    find_config_file,
    has_site_folders,
    is_sonne_directory,
)

# Set up logging
logging.basicConfig(
    level=logging.INFO, format="%(asctime)s  %(levelname)-8s %(message)s", datefmt="%H:%M:%S"
)
logger = logging.getLogger("sonne")

# Rich output for interactive use. Setting this to None routes CLI output
# through the "sonne" logger instead (plain text; used by tests).
console = Console()

DEFAULT_SERVE_HOST = "localhost"
DEFAULT_SERVE_PORT = 8000
BROWSER_OPEN_DELAY_SECONDS = 1.0
OBSERVER_STOP_TIMEOUT_SECONDS = 5

# watchdog (>= 2.3) also reports files being read. A build reads the watched
# files, so treating these as changes makes every rebuild trigger another.
READ_ONLY_WATCH_EVENTS = frozenset({"opened", "closed_no_write"})
# Source folders serve --watch rebuilds for.
WATCHED_PATH_KEYS = ("content", "data", "scripts", "static", "templates")

# The installed Sonne package, watched by `serve` for code changes.
SONNE_PACKAGE_DIR = Path(__file__).resolve().parent.parent

SourceFingerprint = tuple[tuple[str, int, int], ...]


# "  title: ..." directly under a top-level "site:" (sonne new sets it).
SITE_TITLE_LINE = re.compile(r"(?m)(^site:[ \t]*\n(?:[ \t]+.*\n)*?[ \t]+title:[ \t]*).*$")

# Set by `sonne -q`: print nothing but errors (logging is at ERROR too).
_quiet = False


def _use_rich() -> bool:
    return console is not None


def _say(message: str) -> None:
    """click.echo for progress and success messages; silent with -q."""
    if not _quiet:
        click.echo(message)


def _print_traceback_if_verbose() -> None:
    """Show the active exception's traceback, but only with -v."""
    if logger.isEnabledFor(logging.DEBUG):
        traceback.print_exc()


def check_sonne_directory(path: str) -> bool:
    """Check if directory looks like a Sonne project and provide helpful guidance.

    Args:
        path: Directory path to check.

    Returns:
        True if appears to be Sonne directory, False otherwise.
    """
    if is_sonne_directory(path):
        return True

    if has_site_folders(path):
        advice = [
            "It has site folders but no config file. Add a sonne.yaml next to them",
            "(an empty file uses every default), or pass one with --config.",
        ]
    else:
        advice = ["To create a new Sonne site:", "  sonne new -p my-site -t blog"]
    if _use_rich():
        console.print(
            Panel(
                "[bold red]Not a Sonne Project[/bold red]\n\n"
                f"The directory [cyan]{markup_escape(str(path))}[/cyan] doesn't contain a Sonne configuration file.\n\n"
                + "\n".join(advice)
                + "\n",
                title="Error",
                border_style="red",
            )
        )
    else:
        for line in [
            f"Not a Sonne project: {path} doesn't contain a Sonne configuration file.",
            *advice,
        ]:
            logger.error(line)
    return False


def _report_problems(heading: str, problems: list[str], severity: int) -> None:
    """Print a headed list of problems (rich if available, else the log).

    Args:
        heading: Title such as "Configuration warnings".
        problems: One message per problem.
        severity: logging.WARNING (yellow) or logging.ERROR (bold red).
    """
    if _use_rich():
        if severity >= logging.ERROR:
            console.print(f"\n[bold red]{markup_escape(heading)} ({len(problems)}):[/bold red]")
            bullet = "[red]-[/red]"
        else:
            console.print(f"[yellow]{markup_escape(heading)} ({len(problems)}):[/yellow]")
            bullet = "[yellow]-[/yellow]"
        for problem in problems:
            console.print(f"  {bullet} {markup_escape(str(problem))}")
        console.print()
    else:
        logger.log(severity, f"{heading} ({len(problems)}):")
        for problem in problems:
            logger.log(severity, f"  {problem}")


# Main CLI group
@click.group()
@click.version_option()
@click.option("--verbose", "-v", count=True, help="Increase verbosity.")
@click.option("--quiet", "-q", is_flag=True, help="Suppress all output except errors.")
@click.pass_context
def cli(ctx, verbose, quiet):
    """Sonne - A minimalist static site generator optimized for low footprint sites.

    Designed to create efficient websites with minimal resource requirements.
    """
    global _quiet
    _quiet = quiet
    if quiet:
        logger.setLevel(logging.ERROR)
    else:
        levels = [logging.INFO, logging.DEBUG]
        logger.setLevel(levels[min(verbose, len(levels) - 1)])

    ctx.ensure_object(dict)
    ctx.obj["start_time"] = time.time()


@cli.command()
@click.option(
    "--path",
    "-p",
    type=click.Path(exists=True),
    default=None,
    help="Path to the site directory (default: the current directory).",
)
@click.option(
    "--config", "-c", type=click.Path(exists=False), help="Path to the configuration file."
)
@click.option("--clean", is_flag=True, help="Clean the output directory before building.")
@click.option("--skip-images", is_flag=True, help="Skip image processing during build.")
@click.option("--skip-cache", is_flag=True, help="Ignore cache and rebuild everything.")
@click.option("--dev", is_flag=True, help="Build site for development environment.")
@click.option("--no-progress", is_flag=True, help="Disable progress bars.")
@click.option("--perf", is_flag=True, help="Show detailed performance breakdown after build.")
@click.option(
    "--a11y-strict",
    is_flag=True,
    help="Fail the build on accessibility issues (build.accessibility_checks: error); for CI.",
)
@click.option(
    "--yes",
    "-y",
    is_flag=True,
    help="Continue past confirmation prompts (e.g. template errors); for CI.",
)
@click.pass_context
def build(
    ctx, path, config, clean, skip_images, skip_cache, dev, no_progress, perf, a11y_strict, yes
):
    """Build the static site.

    This command processes your content, templates, and assets to generate
    a complete static website in the output directory.

    Examples:
        sonne build                    # Build in current directory
        sonne build -p ./my-site      # Build specific directory
        sonne build --clean           # Clean build from scratch
        sonne build --dev             # Build for development
    """
    path = path or os.getcwd()
    try:
        # An explicit --config says where the site's settings are.
        if not config:
            if not check_sonne_directory(path):
                sys.exit(1)
            path = _site_dir(path)
        _announce_build(path, no_progress)

        config_obj = _load_build_config(path, config, dev)
        if a11y_strict:
            config_obj.set("build", "accessibility_checks", value="error")
        generator = SiteGenerator(config_obj, base_dir=path)
        _confirm_templates_or_exit(generator, yes)

        output_dir = generator.paths["output"]
        if clean:
            _clean_output(generator, output_dir)
        stats = generator.generate(
            skip_images=skip_images, skip_cache=skip_cache, show_progress=not no_progress
        )

        _announce_build_complete(time.time() - ctx.obj["start_time"], output_dir)
        if generator.accessibility_report is not None:
            _say(generator.accessibility_report.summary())
        if perf and stats:
            _echo_degrading_unencodable(stats.format_report(verbose=True, perf=True))
        if stats and stats.errors:
            # Failed pages were written as error pages: never report success,
            # or CI would deploy them.
            _report_problems("Build errors", stats.errors, logging.ERROR)
            sys.exit(1)

    except SystemExit:
        raise
    except Exception as e:
        if _use_rich():
            console.print(f"\n[bold red]Build failed:[/bold red] {markup_escape(str(e))}\n")
        else:
            logger.error(f"Build failed: {e}")
        _print_traceback_if_verbose()
        sys.exit(1)


def _announce_build(path: str, no_progress: bool) -> None:
    if _quiet:
        return
    if _use_rich() and not no_progress:
        console.print("\n[bold cyan]Building Sonne Site[/bold cyan]")
        console.print(f"[dim]Location: {markup_escape(str(path))}[/dim]\n")
    else:
        logger.info(f"Build started  [{path}]")


def _site_dir(path: str) -> str:
    """The folder of the site path belongs to: the one holding its config file.

    Run from a subfolder (content/, output/), config discovery finds the
    config in a parent folder; the site's paths are relative to that folder,
    not to where the command was run (B79).
    """
    found = find_config_file(path)
    if found is None or found[1] == 0:
        return os.path.abspath(path)
    site_dir = os.path.dirname(os.path.abspath(found[0]))
    logger.info(f"Using the site at {site_dir}")
    return site_dir


def _load_build_config(path: str, config_path: str, dev: bool) -> Config:
    """Load and validate the site config, reporting warnings; apply --dev."""
    config = Config(config_path or None, base_dir=path)
    validation_warnings = config.validate()
    if validation_warnings:
        _report_problems("Configuration warnings", validation_warnings, logging.WARNING)
    if dev:
        _use_dev_environment(config)
        logger.info("Environment: development")
    return config


def _load_site_config(base_dir: str, dev: bool = False) -> Config:
    """The site's config, switched to the dev environment for --dev."""
    config = Config(base_dir=base_dir)
    if dev:
        _use_dev_environment(config)
    return config


def _use_dev_environment(config: Config) -> None:
    """--dev: use the dev entries of settings such as url_style."""
    config.set("environment", value="dev")


def _confirm_templates_or_exit(generator: SiteGenerator, assume_yes: bool) -> None:
    """Report template errors and exit unless the user (or --yes) continues."""
    template_errors = generator.template_processor.validate_templates()
    if not template_errors:
        return
    _report_problems("Template validation errors", template_errors, logging.ERROR)

    if assume_yes:
        logger.warning("Continuing despite template errors (--yes)")
    elif not sys.stdin.isatty():
        # Non-interactive (CI, pipes): don't hang on a prompt
        logger.error(
            "Template errors and no TTY to confirm; pass --yes to continue anyway. Build cancelled"
        )
        sys.exit(1)
    elif not click.confirm("Templates have errors. Continue anyway?", default=False):
        logger.info("Build cancelled")
        sys.exit(1)


def _clean_output(generator: SiteGenerator, output_dir: str) -> None:
    if _use_rich() and not _quiet:
        console.print("[yellow]Cleaning output directory...[/yellow]")
    else:
        logger.info(f"Cleaning output directory  [{output_dir}]")
    generator.clean_output()


def _announce_build_complete(elapsed_seconds: float, output_dir: str) -> None:
    if _quiet:
        return
    if _use_rich():
        console.print(f"\n[bold green]Build complete[/bold green]  ({elapsed_seconds:.2f}s)")
        console.print(f"[dim]Output: {markup_escape(str(output_dir))}[/dim]\n")
    else:
        logger.info(f"Build complete  {elapsed_seconds:.2f}s  [{output_dir}]")


def _echo_degrading_unencodable(text: str) -> None:
    """Echo text, replacing characters stdout's encoding cannot represent.

    Reports use glyphs (✓, █, ⚡) that a cp1252 pipe or redirect on Windows
    cannot encode; printing them must never turn a finished build into a
    failed one.
    """
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    click.echo(text.encode(encoding, errors="replace").decode(encoding))


@cli.command()
@click.option(
    "--path",
    "-p",
    type=click.Path(),
    default=None,
    help="Where to create the site (default: the current directory).",
)
@click.option(
    "--template",
    "-t",
    type=click.Choice(["blog", "portfolio", "minimal", "solar"]),
    default="minimal",
    help="Site template to use.",
)
@click.option("--name", "-n", help="Site name (used in configuration).")
@click.option("--force", "-f", is_flag=True, help="Overwrite existing files.")
def new(path, template, name, force):
    """Create a new Sonne site from a template."""
    try:
        site_path = Path(path or os.getcwd())
        site_name = name or site_path.resolve().name

        if site_path.exists() and any(site_path.iterdir()) and not force:
            logger.error(f"Directory exists and is not empty: {site_path}")
            logger.error("Use --force to overwrite existing files")
            sys.exit(1)

        logger.info(f"Creating new {template} site: {site_name} at {site_path}")
        os.makedirs(site_path, exist_ok=True)
        _copy_site_template(template, site_path)
        _set_site_title(site_path / "sonne.yaml", site_name)

        logger.info(f"Site created successfully at {site_path}")
        logger.info("To build your site, run: sonne build")

    except Exception as e:
        logger.error(f"Error creating site: {e}")
        _print_traceback_if_verbose()
        sys.exit(1)


def _copy_site_template(template: str, site_path: Path) -> None:
    template_dir = Path(__file__).parent.parent / "templates" / template
    if not template_dir.exists():
        logger.error(f"Template not found: {template}")
        sys.exit(1)
    copytree(
        template_dir,
        site_path,
        dirs_exist_ok=True,
        ignore=ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".git"),
    )


def _set_site_title(config_path: Path, site_name: str) -> None:
    """Write the site name into the template's own config, if it has one.

    Replaces the value of the ``title:`` line under ``site:`` in the text,
    so the starter's comments and layout stay (B83); a config without such a
    line is rewritten through YAML instead.
    """
    if not config_path.exists():
        return
    text = config_path.read_text(encoding="utf-8")
    # A YAML scalar, quoted when needed ('yes', 'a: b'); "..." ends a plain one.
    title = yaml.safe_dump(site_name, allow_unicode=True).removesuffix("...\n").strip()
    edited, count = SITE_TITLE_LINE.subn(lambda m: f"{m.group(1)}{title}", text, count=1)
    if count == 0 or (yaml.safe_load(edited) or {}).get("site", {}).get("title") != site_name:
        site_config = yaml.safe_load(text) or {}
        site_config.setdefault("site", {})["title"] = site_name
        edited = yaml.dump(
            site_config, default_flow_style=False, sort_keys=False, allow_unicode=True
        )
    config_path.write_text(edited, encoding="utf-8")


@cli.command()
@click.option(
    "--path",
    "-p",
    type=click.Path(exists=True, file_okay=False),
    default=None,
    help="Path to the site directory (default: the current directory).",
)
@click.option(
    "--config",
    "-c",
    "config_file",
    type=click.Path(exists=True, dir_okay=False),
    default=None,
    help="Config file to migrate (default: the one in the site directory).",
)
@click.option(
    "--write", is_flag=True, help="Apply the changes, keeping a .bak backup. Default: dry run."
)
def migrate(path, config_file, write):
    """Update a site's config file for this version of Sonne.

    Renames deprecated keys to their replacements and removes keys that no
    longer exist or have no effect, then shows the changes as a diff. Nothing
    is written unless --write is given; then the original is kept as
    <file>.bak (or .bak.1, .bak.2, ...).

    Examples:
        sonne migrate                 # show what would change
        sonne migrate --write         # apply it
    """
    site_dir = path or os.getcwd()
    target = Path(config_file) if config_file else _site_config_file(site_dir)
    if target is None:
        click.echo(f"No Sonne config file found in {site_dir}", err=True)
        sys.exit(1)

    try:
        plan = plan_migration(target)
    except (ValueError, yaml.YAMLError, json.JSONDecodeError) as e:
        click.echo(f"Cannot migrate {target}: {e}", err=True)
        sys.exit(1)

    if not plan.needed:
        click.echo(f"{target}: already up to date, nothing to migrate.")
        return
    _report_migration_plan(plan)
    if not write:
        click.echo("Dry run: nothing was written. Run again with --write to apply it.")
        return
    backup = write_migration(plan)
    click.echo(f"Updated {target} (original saved as {backup.name}).")


def _site_config_file(site_dir: str) -> Optional[Path]:
    """The config file in site_dir itself (parents are not searched here)."""
    found = config_file_in(os.path.abspath(site_dir))
    return Path(found) if found else None


def _report_migration_plan(plan: MigrationPlan) -> None:
    click.echo(f"{plan.config_path}:")
    for description in plan.descriptions():
        click.echo(f"  - {description}")
    click.echo()
    _echo_degrading_unencodable(plan.diff())
    if plan.is_json:
        click.echo("Note: the JSON file is rewritten with 2-space indentation.")
    elif not plan.edited_in_place:
        click.echo(
            "WARNING: this file could not be edited in place, so it is rewritten as a "
            "whole: its comments and formatting will NOT be kept. Review the diff, or "
            "edit the listed keys by hand instead."
        )


class QuietHTTPRequestHandler(http.server.SimpleHTTPRequestHandler):
    """HTTP request handler with quiet logging."""

    def log_message(self, format, *args):
        """Suppress log messages unless in debug mode."""
        if logger.isEnabledFor(logging.DEBUG):
            super().log_message(format, *args)


class ReuseAddrTCPServer(socketserver.ThreadingTCPServer):
    """The dev server: a thread per connection, rebinding at once after a restart.

    Threads, because browsers open spare connections that send nothing; one
    request at a time would wait on them and hang every page load. Address
    reuse skips the TIME_WAIT delay when the server is restarted.
    """

    allow_reuse_address = True
    daemon_threads = True  # Ctrl+C must not wait for open connections


def _rebuild_site(base_dir: str, dev: bool = False) -> SiteGenerator:
    """Build a site for `sonne serve`, with a freshly loaded config.

    Used for serve's first build and by serve --watch: the config file is in
    the watch set, so each rebuild must re-read it rather than reuse the
    Config captured at serve startup.

    Accessibility failures never stop serve (B87): with
    build.accessibility_checks: error they are reported as warnings, so the
    author can preview the pages to fix them.

    Args:
        base_dir: Absolute path to the site directory.
        dev: Build for the dev environment (serve --dev).

    Returns:
        The generator that built the site (its paths and statistics).
    """
    config = _load_site_config(base_dir, dev)
    if config.accessibility_check_mode() == "error":
        config.set("build", "accessibility_checks", value="warn")
    generator = SiteGenerator(config, base_dir=base_dir)
    generator.generate(skip_cache=False)
    return generator


@cli.command()
@click.option(
    "--path",
    "-p",
    type=click.Path(exists=True),
    default=None,
    help="Path to the site directory (default: the current directory).",
)
@click.option("--port", default=None, type=int, help="Port to serve on.")
@click.option("--host", default=None, help="Host to serve on.")
@click.option("--browser/--no-browser", default=True, help="Open in browser.")
@click.option("--watch/--no-watch", default=True, help="Watch for changes and rebuild.")
@click.option(
    "--dev",
    is_flag=True,
    help="Serve the development environment (dev url_style), like build --dev.",
)
def serve(path, port, host, browser, watch, dev):
    """Serve the site locally for development.

    Always builds the site first, then starts a local web server. With --watch
    enabled (default), the site automatically rebuilds when you make changes to
    content, templates, static files, scripts, or the config.

    Examples:
        sonne serve                        # Serve on http://localhost:8000
        sonne serve --port 3000           # Use different port
        sonne serve --no-browser          # Don't open browser
        sonne serve --no-watch            # Disable auto-rebuild
        sonne serve --dev                 # Use the dev environment settings
    """
    observer = None
    httpd = None
    try:
        # Resolve up front: relative paths would otherwise break watch
        # rebuilds and observer scheduling.
        path = os.path.abspath(path or os.getcwd())
        if not check_sonne_directory(path):
            sys.exit(1)
        path = _site_dir(path)

        config = _load_site_config(path, dev)
        if dev:
            click.echo("Environment: development")
        host = _configured_or_default(host, config.get("serve", "host"), DEFAULT_SERVE_HOST)
        port = _configured_or_default(port, config.get("serve", "port"), DEFAULT_SERVE_PORT)

        # Watch before the first build: an edit saved while it runs (after it
        # read that file) must still trigger a rebuild (B88).
        if watch:
            observer = _start_watching(path, config, dev)
        # The folder the build wrote, defaults filled in (B89: an empty
        # paths.output served the project folder itself).
        output_dir = _initial_build_or_exit(path, dev)

        # Serve the output dir without chdir'ing into it (a chdir broke
        # every later relative-path resolution in watch rebuilds)
        handler = functools.partial(QuietHTTPRequestHandler, directory=output_dir)
        httpd = ReuseAddrTCPServer((host, port), handler)
        port = httpd.server_address[1]  # the port really bound (--port 0 picks one)

        url = f"http://{host}:{port}"
        if browser:
            threading.Timer(BROWSER_OPEN_DELAY_SECONDS, lambda: webbrowser.open(url)).start()

        click.echo(f"Serving at {url}  (Ctrl+C to stop)")
        httpd.serve_forever()

    except KeyboardInterrupt:
        click.echo("\nServer stopped")
    except SystemExit:
        raise
    except Exception as e:
        logger.error(f"Error: {e}")
        _print_traceback_if_verbose()
        sys.exit(1)
    finally:
        if observer is not None:
            observer.stop()
            observer.join(timeout=OBSERVER_STOP_TIMEOUT_SECONDS)
        if httpd is not None:
            httpd.server_close()


def _configured_or_default(cli_value, config_value, default):
    """The CLI value if given, else the config value if set, else default."""
    if cli_value is not None:
        return cli_value
    if config_value is not None:
        return config_value
    return default


def _initial_build_or_exit(path: str, dev: bool) -> str:
    """serve's first build; exits if it cannot run at all.

    Returns:
        The output folder to serve.
    """
    click.echo("Building site...")
    try:
        generator = _rebuild_site(path, dev)
    except Exception as e:
        logger.error(f"Initial build failed: {e}")
        _print_traceback_if_verbose()
        sys.exit(1)
    errors = generator.stats.errors
    click.echo(f"Build complete with {len(errors)} errors" if errors else "Build complete")
    return generator.paths["output"]


class SiteRebuilder:
    """Debounced rebuilds of one site in response to file changes.

    Knows which paths matter (the configured source directories and every
    config filename) and coalesces bursts of events into one rebuild.
    Independent of the file-watching library; see _start_watching.
    """

    DEBOUNCE_SECONDS = 0.4

    def __init__(
        self,
        base_dir: str,
        config: Config,
        dev: bool = False,
        sonne_source_dir: Path = SONNE_PACKAGE_DIR,
    ):
        self.base_dir = base_dir
        self.dev = dev
        # A running server keeps the Sonne code it started with; remember
        # that code so a rebuild can tell the user when it went stale.
        self._sonne_source_dir = sonne_source_dir
        self._startup_fingerprint = _source_fingerprint(sonne_source_dir)
        self._warned_fingerprint: Optional[SourceFingerprint] = None
        self._lock = threading.Lock()
        self._pending = None  # pending debounce timer
        self._building = False
        self._rerun_requested = False  # a change arrived while building

        # Same candidate list config discovery uses — a project using
        # .sonne.yaml etc. must also rebuild on config edits.
        self.watch_files = list(CONFIG_FILENAMES)
        # Called with each new watched folder outside the site folder, which
        # the file watcher must then also observe (B90).
        self.on_new_outside_folder: Optional[Callable[[Path], None]] = None
        self.watch_dirs: list[str] = []
        self._watched_roots: list[Path] = []
        self.watch_config(config)

    def watch_config(self, config: Config) -> None:
        """Watch the source folders this config names (again after a config edit)."""
        self.watch_dirs = [
            directory
            for directory in [config.get("paths", key) for key in WATCHED_PATH_KEYS]
            if directory
        ]
        roots = [
            Path(os.path.normpath(os.path.join(self.base_dir, watched)))
            for watched in self.watch_dirs + self.watch_files
        ]
        site = Path(self.base_dir)
        for root in roots:
            outside = root != site and site not in root.parents
            if outside and root not in self._watched_roots and self.on_new_outside_folder:
                self.on_new_outside_folder(root)
        self._watched_roots = roots

    def outside_folders(self) -> list[Path]:
        """Watched folders outside the site folder (existing ones)."""
        site = Path(self.base_dir)
        return [
            root
            for root in self._watched_roots
            if root != site and site not in root.parents and root.is_dir()
        ]

    def file_changed(self, changed_path: str) -> None:
        """Schedule a rebuild if changed_path affects the site."""
        if not self.affects_site(changed_path):
            return
        # Reset debounce timer on every relevant event
        with self._lock:
            if self._pending:
                self._pending.cancel()
            self._pending = threading.Timer(self.DEBOUNCE_SECONDS, self._rebuild)
            self._pending.daemon = True
            self._pending.start()

    def affects_site(self, changed_path: str) -> bool:
        """Whether changed_path is a config file or inside a watched directory.

        Compared by path components, so configured paths may use either
        separator, a ./ prefix, or be absolute.
        """
        changed = Path(os.path.abspath(changed_path))
        return any(changed == root or root in changed.parents for root in self._watched_roots)

    def _rebuild(self) -> None:
        """Rebuild; if another change lands mid-build, rebuild again after it.

        The build may already have read the changed file's old contents, so
        a change during a build must not be dropped.
        """
        with self._lock:
            if self._building:
                self._rerun_requested = True
                return
            self._building = True
        try:
            while True:
                self._rebuild_once()
                with self._lock:
                    if not self._rerun_requested:
                        self._building = False
                        return
                    self._rerun_requested = False
        except BaseException:
            # Only abnormal exits get here; the normal exit above already
            # released the flag under the lock.
            with self._lock:
                self._building = self._rerun_requested = False
            raise

    def _rebuild_once(self) -> None:
        self._warn_if_sonne_changed()
        try:
            click.echo("\nChange detected — rebuilding...")
            # Fresh Config: the edit may have BEEN the config
            generator = _rebuild_site(self.base_dir, self.dev)
            self.watch_config(generator.config)
            errors = generator.stats.errors
            click.echo(f"Rebuilt with {len(errors)} errors" if errors else "Rebuilt")
        except Exception as e:
            click.echo(f"Rebuild failed: {e}")
            _print_traceback_if_verbose()

    def _warn_if_sonne_changed(self) -> None:
        """Warn (once per new version) when Sonne's own code changed since startup.

        The server process still runs the code it started with, so an
        upgraded or edited Sonne only takes effect after a restart.
        """
        current = _source_fingerprint(self._sonne_source_dir)
        if current in (self._startup_fingerprint, self._warned_fingerprint):
            return
        self._warned_fingerprint = current
        logger.warning(
            f"Sonne itself has changed since `sonne serve` started ({self._sonne_source_dir}). "
            "This server keeps running the old code: stop it and run `sonne serve` again "
            "to use the new version."
        )


def _source_fingerprint(package_dir: Path) -> SourceFingerprint:
    """(path, mtime_ns, size) of every .py file under package_dir: cheap to compare.

    Files that vanish while being scanned are skipped.
    """
    entries = []
    for source_file in package_dir.rglob("*.py"):
        if "__pycache__" in source_file.parts:
            continue
        try:
            stat = source_file.stat()
        except OSError:
            continue
        rel_path = source_file.relative_to(package_dir).as_posix()
        entries.append((rel_path, stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(entries))


def _paths_touched_by(event) -> list[str]:
    """Paths a watchdog event changed.

    A move reports both ends: editors that save by writing a temp file and
    renaming it over the original produce only a move whose destination is
    the real file. Moves count for directories too (a folder of posts moved
    into content/); other directory events are ignored, and so are events
    that only read a file.
    """
    if event.event_type in READ_ONLY_WATCH_EVENTS:
        return []
    if event.event_type == "moved":
        return [path for path in (event.src_path, getattr(event, "dest_path", "")) if path]
    if event.is_directory and event.event_type != "deleted":
        return []
    # A deleted folder counts: moving one to the trash from outside the
    # watched tree reports only that (B90).
    return [event.src_path]


def _start_watching(path: str, config: Config, dev: bool = False) -> Optional[BaseObserver]:
    """Start a watchdog observer that feeds a SiteRebuilder.

    Returns:
        The running observer.
    """
    rebuilder = SiteRebuilder(path, config, dev)

    class _WatchdogAdapter(FileSystemEventHandler):
        def on_any_event(self, event):
            for changed_path in _paths_touched_by(event):
                rebuilder.file_changed(changed_path)

    observer = Observer()
    handler = _WatchdogAdapter()
    observer.schedule(handler, path, recursive=True)
    for folder in rebuilder.outside_folders():  # e.g. paths.templates: ../shared
        observer.schedule(handler, str(folder), recursive=True)

    def watch_outside_folder(folder: Path) -> None:
        if folder.is_dir():
            observer.schedule(handler, str(folder), recursive=True)

    rebuilder.on_new_outside_folder = watch_outside_folder
    observer.start()
    click.echo(f"Watching: {', '.join([*rebuilder.watch_dirs, 'config'])}")
    return observer


def main():
    """Main entry point for CLI."""
    cli(obj={})


if __name__ == "__main__":
    main()
