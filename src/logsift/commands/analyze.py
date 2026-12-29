"""Analyze subcommand implementation.

Analyzes an existing log file and outputs results.
"""

import shlex
import sys
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.markup import escape

from logsift.cache.manager import CacheManager
from logsift.cache.manager import SavedKind
from logsift.commands.find_saved_file import choose_file
from logsift.commands.find_saved_file import latest_file
from logsift.core.analyzer import Analyzer
from logsift.monitor.watcher import LogWatcher
from logsift.output.analysis_format import AnalysisFormat
from logsift.output.analysis_format import print_analysis
from logsift.output.analysis_format import renderings_to_save
from logsift.output.markdown_formatter import format_markdown
from logsift.output.terminal_text import strip_control_sequences

console = Console()
stderr_console = Console(stderr=True)


def analyze_log(log_file: str, output_format: str = AnalysisFormat.AUTO, save: bool = True) -> None:
    """Analyze an existing log file.

    Args:
        log_file: Path to the log file to analyze
        output_format: An AnalysisFormat value
        save: Whether to auto-save the analysis result (default: True)
    """
    log_path = Path(log_file)
    analysis_result = Analyzer().analyze(read_log(log_path))

    # The analysis takes a stem of its own. The log may be a monitored run's log. That run's saved
    # analysis holds the run's summary, and an analysis of a file has none to replace it with.
    if save:
        save_analysis(CacheManager(), analysis_result, CacheManager.new_stem(log_path.stem))

    print_analysis(analysis_result, output_format)


def read_log(path: Path) -> str:
    """The whole log at path, read as UTF-8. A log that is missing or unreadable ends the command with exit 1."""
    if not path.exists():
        stderr_console.print(f'[red]Error: Log file not found: {path}[/red]', soft_wrap=True)
        sys.exit(1)
    try:
        return path.read_text(encoding='utf-8')
    except OSError as e:
        stderr_console.print(f'[red]Error reading log file: {e}[/red]', soft_wrap=True)
        sys.exit(1)


def save_analysis(cache: CacheManager, analysis_result: dict[str, Any], stem: str) -> None:
    """Save every rendering of an analysis under stem.

    Each file that could not be saved is named on stderr, so a later `latest` that finds none is explained.
    """
    for failure in cache.save_analysis(renderings_to_save(analysis_result), stem):
        stderr_console.print(f'[yellow]Warning: analysis not saved to {failure}[/yellow]', soft_wrap=True)


# Paths a caller may have meant as a flag. When no file by that name exists, the usage error names the flag.
FORMER_SENTINELS = {'latest': '--latest', 'browse': '--choose'}


def log_file_for(path: str | None, latest: bool, choose: bool, tail: bool) -> str:
    """The log file analyze reads: the path given, the most recently written raw log with latest, or one picked with choose."""
    inputs = {'a log file': path is not None, '--latest': latest, '--choose': choose}
    given = [name for name, was_given in inputs.items() if was_given]
    if len(given) != 1:
        if given:
            got = ' and '.join(given)
            stderr_console.print(f'[red]Error: give analyze only one of a log file, --latest or --choose; got {got}[/red]', soft_wrap=True)
        else:
            stderr_console.print('[red]Error: give analyze one of a log file, --latest or --choose[/red]')
        path_word = shlex.quote(path) if path is not None else '<path>'
        stderr_console.print('Run one of:')
        for command in (f'logsift analyze {path_word}', 'logsift analyze --latest', 'logsift analyze --choose'):
            stderr_console.print(f'  {command}', markup=False, highlight=False, soft_wrap=True)
        raise typer.Exit(2)

    if path is not None:
        if path in FORMER_SENTINELS and not Path(path).exists():
            stderr_console.print(f'[red]Error: Log file not found: {path}[/red]')
            stderr_console.print(f'To analyze a captured log, pass {FORMER_SENTINELS[path]}')
            raise typer.Exit(2)
        return path

    if latest:
        log_file = str(latest_file(SavedKind.RAW, None))
    else:
        log_file = str(choose_file(SavedKind.RAW, 'Choose a log to analyze', '`logsift analyze --latest`, or `logsift analyze <path>`'))

    action = 'Stream analyzing' if tail else 'Analyzing'
    stderr_console.print(f'[cyan]{action}: {log_file}[/cyan]\n')
    return log_file


def show_stream_analysis(file_path: Path, result: dict[str, Any], lines_count: int) -> None:
    """Redraw the stream view: the file, its line, error and warning counts, then the issues or a clean line."""
    console.clear()
    console.print(f'[blue]Stream analyzing:[/blue] {escape(str(file_path))}')
    errors = result['stats']['total_errors']
    warnings = result['stats']['total_warnings']
    console.print(f'Lines: {lines_count} | Errors: {errors} | Warnings: {warnings}\n')

    if errors > 0 or warnings > 0:
        # The issues quote the log, so they print as plain characters with no control sequence left.
        console.print(strip_control_sequences(format_markdown(result)), markup=False, highlight=False)
    else:
        console.print('[green]✓[/green] No errors or warnings detected')


def stream_analyze_log(log_file: str, interval: int = 1) -> None:
    """Stream analyze a log file (analyze entire file, then continue as it grows).

    Starts by analyzing the entire existing content of the file, then continues
    to monitor for new lines and re-analyze as the file grows.

    Args:
        log_file: Path to the log file to analyze
        interval: Update interval in seconds for checking new lines
    """
    file_path = Path(log_file).expanduser().resolve()
    existing_content = read_log(file_path)

    stderr_console.print(f'[blue]Stream analyzing:[/blue] {file_path}')
    stderr_console.print(f'[dim]Update interval: {interval}s (Press Ctrl+C to stop)[/dim]\n')

    analyzer = Analyzer()
    lines_count = len(existing_content.splitlines())

    if existing_content:
        show_stream_analysis(file_path, analyzer.analyze(existing_content), lines_count)

    accumulated_content = existing_content

    def process_new_lines(lines: list[str]) -> None:
        """Re-analyze once for each batch of lines the watcher reads in an interval."""
        nonlocal accumulated_content, lines_count
        accumulated_content += ''.join(line + '\n' for line in lines)
        lines_count += len(lines)
        show_stream_analysis(file_path, analyzer.analyze(accumulated_content), lines_count)

    watcher = LogWatcher(file_path, interval)

    try:
        watcher.watch(process_new_lines)
    except KeyboardInterrupt:
        stderr_console.print('\n[yellow]Stopped stream analysis[/yellow]')
        watcher.stop()
        sys.exit(0)
