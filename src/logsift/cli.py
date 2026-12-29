"""Main CLI application using Typer.

This module defines the primary logsift command-line interface with subcommands for monitoring, analyzing, and managing logs.
"""

import json
from collections.abc import Iterable
from importlib.metadata import PackageNotFoundError
from importlib.metadata import distribution
from typing import Annotated
from typing import cast

import typer
from pyselfupdate import Config
from pyselfupdate import notify
from pyselfupdate.typercmd import add_update_command
from rich.console import Console

from logsift import __version__
from logsift import xdg_dirs
from logsift.cache.manager import SavedKind
from logsift.commands.analyze import analyze_log
from logsift.commands.analyze import log_file_for
from logsift.commands.analyze import stream_analyze_log
from logsift.commands.analyzed import choose_analysis
from logsift.commands.analyzed import clean_analyzed
from logsift.commands.analyzed import show_latest_analyzed
from logsift.commands.config import show_config
from logsift.commands.find_saved_file import IntervalOption
from logsift.commands.find_saved_file import NameArgument
from logsift.commands.find_saved_file import TailOption
from logsift.commands.logs import choose_log
from logsift.commands.logs import clean_logs
from logsift.commands.monitor import PROGRESS_REPORT_INTERVAL_SECONDS
from logsift.commands.monitor import monitor_command
from logsift.commands.saved_file_commands import add_latest_command
from logsift.commands.saved_file_commands import add_list_command
from logsift.commands.saved_file_commands import create_kind_group
from logsift.config.loader import ConfigError
from logsift.config.loader import default_map
from logsift.config.loader import load_user_config
from logsift.output.analysis_format import RENDERINGS
from logsift.output.analysis_format import AnalysisFormat


def in_backticks_joined(names: Iterable[str], conjunction: str) -> str:
    """Each name in backticks, joined as prose: `a`, `b` and `c`."""
    quoted = [f'`{name}`' for name in names]
    return f'{", ".join(quoted[:-1])} {conjunction} {quoted[-1]}'


# The kinds and formats the help names are read from SavedKind and RENDERINGS, so a kind or format added there is named here.
app = typer.Typer(
    name='logsift',
    help=(
        'LLM-optimized log analysis for automated error diagnosis.\n\n'
        'Start with `logsift monitor -- <command>`. It runs the command, saves its output '
        'and prints the errors it found. Reach for `logsift analyze` only when the log '
        'already exists: a file another tool wrote, or `--latest` to re-run the patterns '
        'over the last capture.\n\n'
        '`logs` holds what a run printed, and `analyzed` holds what logsift found in it, '
        'rendered as Markdown. Open `logs` to read the raw output, and `analyzed` to reread the '
        f'errors without running the command again. {in_backticks_joined(SavedKind, "and")} each show one '
        'kind of saved file exactly as it is stored: the raw log, or the analysis as `--format` '
        f'printed it in {in_backticks_joined(RENDERINGS, "or")}.'
    ),
    add_completion=False,
    no_args_is_help=True,
    pretty_exceptions_enable=False,
    epilog=(
        '\b\n'
        'Examples:\n'
        '  # Run a build, then print the errors it hit\n'
        '  logsift monitor -- make build\n'
        '  # Print only the analysis, as JSON\n'
        '  logsift monitor -q --format json -- pytest tests/\n'
        '  # Re-run the patterns over the last capture\n'
        '  logsift analyze --latest\n'
        '  # Reread the latest analysis of a run named build\n'
        '  logsift analyzed latest build\n\n'
        '`logsift <command> --help` describes one command.'
    ),
)
console = Console()

# Shared by the `update` command and the daily check in the callback below, so
# the notice cannot name a release the update command would not install.
UPDATE_CONFIG = Config(tool='logsift', owner='datapointchris')
add_update_command(app, UPDATE_CONFIG)

# Typer lists a command with no panel, such as `help`, `update` and `config`, first, under "Commands".
ANALYZE_PANEL = 'Analyze'
BROWSE_PANEL = 'Browse saved runs'


def installed_commit() -> str | None:
    """The commit uv records in direct_url.json for a git install, or None for any other install.

    A branch install reports one version for many commits, so the commit is what names the build.
    """
    try:
        recorded = json.loads(distribution('logsift').read_text('direct_url.json') or '{}')
        return recorded.get('vcs_info', {}).get('commit_id')
    except (PackageNotFoundError, ValueError, AttributeError):
        return None


def version_callback(value: bool) -> None:
    """Print `logsift <version>`, then ` @ <sha8>` for a git install."""
    if value:
        commit = installed_commit()
        console.print(f'logsift {__version__} @ {commit[:8]}' if commit else f'logsift {__version__}')
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        None,
        '--version',
        '-V',
        callback=version_callback,
        is_eager=True,
        help='Display the logsift version',
    ),
) -> None:
    """Load config.toml for every command, and queue the daily update notice."""
    # pyselfupdate's notify never raises, and its default defer=True prints the
    # notice at interpreter exit, after the command's own output.
    # `logsift update` is the only place an update failure is reported, and is
    # skipped here because it is about to do the thing the notice would suggest.
    if ctx.invoked_subcommand != 'update':
        notify(UPDATE_CONFIG)

    # Click builds the subcommand's context after this callback, so it inherits this default_map.
    try:
        ctx.default_map = default_map(load_user_config(xdg_dirs.config_file()))
    except ConfigError as fault:
        typer.echo(f'Error: {fault}', err=True)
        raise typer.Exit(1) from None


@app.command(rich_help_panel=ANALYZE_PANEL, no_args_is_help=True)
def monitor(
    ctx: typer.Context,
    command: Annotated[list[str] | None, typer.Argument(help='Command to monitor')] = None,
    name: Annotated[
        str | None,
        typer.Option(
            '-n',
            '--name',
            help='Name for this run, used in its saved file names. Taken from the command when omitted',
            envvar='LOGSIFT_SESSION_NAME',
        ),
    ] = None,
    format: Annotated[
        AnalysisFormat,
        typer.Option(
            '--format',
            help='How to print the analysis. auto is markdown on a terminal and toon when piped',
            envvar='LOGSIFT_OUTPUT_FORMAT',
        ),
    ] = AnalysisFormat.AUTO,
    stream: Annotated[
        bool,
        typer.Option(
            '--stream',
            help='Print every line of output as it arrives, instead of a progress report every --interval',
        ),
    ] = False,
    update_interval: Annotated[
        int,
        typer.Option(
            '-i',
            '--interval',
            help='Seconds between progress reports when not streaming',
            envvar='LOGSIFT_UPDATE_INTERVAL',
        ),
    ] = PROGRESS_REPORT_INTERVAL_SECONDS,
    notify: Annotated[
        bool,
        typer.Option(
            '--notify',
            help='Send desktop notification on completion (requires notify-send or osascript)',
        ),
    ] = False,
    append: Annotated[
        bool,
        typer.Option(
            '--append',
            help='Append to existing log instead of creating new (useful for iterative debugging)',
        ),
    ] = False,
    quiet: Annotated[
        bool,
        typer.Option('--quiet', '-q', help='Print only the analysis: no banner, progress or summary on stderr'),
    ] = False,
) -> None:
    """Monitor a command and analyze its output for errors

    Runs a command while capturing both stdout and stderr, then analyzes the
    output using pattern matching to identify errors and warnings. Results are
    cached and can be re-analyzed later.

    By default, shows a progress update every --interval seconds. Use --stream
    to see all output in real-time.

    Exits 0 when the command succeeds, 1 when it fails or logsift cannot run
    it, and 2 for a usage error. A failed command's own status is printed on
    stderr and kept in the analysis summary's exit_code.

    \b
    Examples:
        logsift monitor -- make build
        logsift monitor --stream -- npm install
        logsift monitor -q -- pre-commit run --files file.py
        logsift monitor --format json -- docker build -t myapp .
    """
    if not command:
        typer.echo('Error: name the command to monitor after --, as in `logsift monitor -- make build`', err=True)
        raise typer.Exit(2)
    monitor_command(
        command,
        name=name,
        output_format=format,
        stream=stream,
        update_interval=update_interval,
        quiet=quiet,
        notify=notify,
        append=append,
    )


@app.command(rich_help_panel=ANALYZE_PANEL, no_args_is_help=True)
def analyze(
    ctx: typer.Context,
    log_file: Annotated[str | None, typer.Argument(help='The log file to analyze')] = None,
    latest: Annotated[bool, typer.Option('--latest', help='Analyze the log monitor wrote most recently')] = False,
    choose: Annotated[bool, typer.Option('--choose', help='Pick a log monitor captured with fzf. Needs a terminal')] = False,
    format: Annotated[
        AnalysisFormat,
        typer.Option(
            '--format',
            help='How to print the analysis. auto is markdown on a terminal and toon when piped',
            envvar='LOGSIFT_OUTPUT_FORMAT',
        ),
    ] = AnalysisFormat.AUTO,
    tail: TailOption = False,
    interval: IntervalOption = 1,
    no_save: Annotated[
        bool,
        typer.Option(
            '--no-save',
            help='Do not save analysis results to cache (useful for testing)',
        ),
    ] = False,
) -> None:
    """Analyze an existing log file for errors and patterns

    Analyzes a log file (from disk or cache) and extracts errors and warnings,
    with a fix hint where a pattern has one. Works with any log format
    (JSON, structured, plain text).

    By default, analysis results are saved in all formats (JSON, TOON, Markdown).
    Use --no-save to skip saving (useful when testing pattern changes).

    \b
    Examples:
        logsift analyze /var/log/app.log
        logsift analyze --format json build.log
        logsift analyze --latest
        logsift analyze --latest --no-save
        logsift analyze --latest --tail
        logsift analyze --choose
    """
    log_file = log_file_for(log_file, latest, choose, tail)
    if tail:
        stream_analyze_log(log_file, interval=interval)
    else:
        analyze_log(log_file, output_format=format, save=not no_save)


logs_app = typer.Typer(
    help='Manage cached log files',
    epilog=(
        '\b\n'
        'Examples:\n'
        '  # Page what the most recent run printed\n'
        '  logsift logs latest\n'
        '  # Every cached log, newest first\n'
        '  logsift logs list\n'
        '  # Preview deleting logs older than 30 days\n'
        '  logsift logs clean --days 30 --dry-run'
    ),
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
app.add_typer(logs_app, name='logs', rich_help_panel=BROWSE_PANEL)
add_list_command(logs_app, SavedKind.RAW, 'logs')
add_latest_command(logs_app, SavedKind.RAW, 'logs')


analyzed_app = typer.Typer(
    help='Manage saved analysis results',
    epilog=(
        '\b\n'
        'Examples:\n'
        '  # Reread the errors the most recent run hit\n'
        '  logsift analyzed latest\n'
        '  # The latest analysis of a run named build\n'
        '  logsift analyzed latest build\n'
        '  # Every saved analysis, newest first\n'
        '  logsift analyzed list'
    ),
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
app.add_typer(analyzed_app, name='analyzed', rich_help_panel=BROWSE_PANEL)
add_list_command(analyzed_app, SavedKind.JSON, 'analyzed')


@logs_app.command('clean')
def logs_clean(
    days: Annotated[
        int,
        typer.Option(
            '-d',
            '--days',
            help='Delete logs older than this many days',
            envvar='LOGSIFT_RETENTION_DAYS',
        ),
    ] = 90,
    dry_run: Annotated[
        bool,
        typer.Option(
            '--dry-run',
            help='Show what would be deleted without actually deleting',
        ),
    ] = False,
) -> None:
    """Clean old log files from cache to free up disk space.

    Deletes cached logs older than the specified number of days. Use --dry-run
    to preview what would be deleted before actually removing files.

    \b
    Examples:
        # Preview what would be deleted (safe)
        logsift logs clean --dry-run

        # Delete logs older than 30 days
        logsift logs clean --days 30

        # Aggressive cleanup (only keep last week)
        logsift logs clean --days 7

        # Delete logs older than the --days default
        logsift logs clean
    """
    clean_logs(days=days, dry_run=dry_run)


@logs_app.command('choose')
def logs_choose(
    view: Annotated[bool, typer.Option('--view', help="Search the chosen log's lines in fzf instead of analyzing it")] = False,
    tail: TailOption = False,
    interval: IntervalOption = 1,
) -> None:
    """Pick a cached log with fzf, then analyze it, search it or tail it.

    Needs a terminal and fzf. Without a terminal it exits 2 and names the
    command that takes the log by name instead.

    \b
    Examples:
        # Pick a log and analyze it
        logsift logs choose

        # Pick a log and search its lines
        logsift logs choose --view

        # Pick a log and tail it
        logsift logs choose --tail
    """
    if tail:
        action = 'tail'
    elif view:
        action = 'view'
    else:
        action = 'select'

    choose_log(action=action, interval=interval)


@analyzed_app.command('choose')
def analyzed_choose() -> None:
    """Pick a saved analysis with fzf and page it as Markdown.

    Needs a terminal and fzf. Without a terminal it exits 2 and names the
    command that takes the analysis by name instead.

    \b
    Examples:
        logsift analyzed choose
    """
    choose_analysis()


@analyzed_app.command('latest')
def analyzed_latest(name: NameArgument = None) -> None:
    """Page the most recently written analysis, rendered as Markdown.

    \b
    Examples:
        # Show absolute latest analysis
        logsift analyzed latest

        # Show latest analysis matching "build"
        logsift analyzed latest build
    """
    show_latest_analyzed(name)


@analyzed_app.command('clean')
def analyzed_clean(
    days: Annotated[
        int,
        typer.Option(
            '-d',
            '--days',
            help='Delete analyses older than this many days',
            envvar='LOGSIFT_ANALYZED_RETENTION_DAYS',
        ),
    ] = 30,
    dry_run: Annotated[
        bool,
        typer.Option(
            '--dry-run',
            help='Show what would be deleted without actually deleting',
        ),
    ] = False,
) -> None:
    """Clean old saved analyses from cache.

    Removes the json, toon and md analyses older than the specified number of days.
    Raw logs are left for 'logsift logs clean'.
    Use --dry-run to preview what would be deleted.

    \b
    Examples:
        # Clean analyses older than the --days default
        logsift analyzed clean

        # Clean analyses older than 7 days
        logsift analyzed clean --days 7

        # Preview what would be deleted
        logsift analyzed clean --dry-run
    """
    clean_analyzed(days=days, dry_run=dry_run)


for kind in SavedKind:
    app.add_typer(create_kind_group(kind), name=kind, rich_help_panel=BROWSE_PANEL)


@app.command('config')
def config(ctx: typer.Context) -> None:
    """Print each setting's resolved value and the layer that set it.

    A value comes from its flag, then its environment variable, then
    config.toml in $XDG_CONFIG_HOME/logsift, then logsift's default. FROM
    names the layer that answered, and FILE KEY the config.toml key that
    would set it. A config.toml that fails to parse, or names a key logsift
    does not read, stops every command and names the problem.

    \b
    Examples:
        logsift config
        LOGSIFT_OUTPUT_FORMAT=json logsift config
    """
    show_config(ctx)


@app.command()
def help(
    ctx: typer.Context,
    command: Annotated[str | None, typer.Argument(help='Command to get help for')] = None,
) -> None:
    """Display help information for logsift commands.

    \b
    Examples:
        logsift help
        logsift help monitor
        logsift help analyze
    """
    root_ctx = ctx.parent or ctx
    if command is None:
        typer.echo(root_ctx.get_help())
        return

    # Typer builds the root of an app with subcommands as a TyperGroup.
    group = cast(typer.core.TyperGroup, root_ctx.command)
    cmd = group.get_command(root_ctx, command)
    if cmd is None:
        # A usage error exits 2, so a caller can tell a mistyped name from a command that ran and failed.
        known = ', '.join(group.list_commands(root_ctx))
        typer.echo(f'Error: Unknown command "{command}". The commands are: {known}', err=True)
        raise typer.Exit(2)
    # The command's own context class, which is the one Typer would build for it.
    with cmd.context_class(cmd, info_name=command, parent=root_ctx) as cmd_ctx:
        typer.echo(cmd_ctx.get_help())


if __name__ == '__main__':
    app()
