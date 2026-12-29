"""fzf: picking a saved file, and searching a log's lines."""

import datetime as dt
import shutil
from pathlib import Path

from logsift import process_runner
from logsift.utils.display import human_size
from logsift.utils.timestamps import clock_time

# fzf's statuses for a person who chose nothing: 1 when nothing matched, 130 for Esc or Ctrl-C.
NOTHING_CHOSEN = frozenset({1, 130})


class FzfFailed(Exception):
    """fzf could not start, or ended with a status that means it failed rather than that nothing was chosen."""


def is_fzf_available() -> bool:
    """Check if fzf is installed and available in PATH.

    Returns:
        True if fzf is available, False otherwise
    """
    return shutil.which('fzf') is not None


def select_log_file(log_files: list[dict[str, str | int]], prompt: str = 'Select log file') -> str | None:
    """Use fzf to interactively select a log file.

    Args:
        log_files: List of log file metadata dictionaries (from CacheManager.listing)
        prompt: Prompt text to show in fzf

    Returns:
        Path to selected log file, or None when the list is empty or the person chose nothing

    Raises:
        FzfFailed: fzf could not start, ended with any other status, or printed a line that is not an entry

    Example:
        logs = CacheManager().listing(SavedKind.RAW)
        selected = select_log_file(logs, "Choose log to analyze")
    """
    if not log_files:
        return None

    entries = []
    for log in log_files:
        modified = clock_time(dt.datetime.fromisoformat(str(log['modified_iso'])))
        display = f'{log["name"]} ({human_size(int(log["size_bytes"]))}) - {modified}'
        path = str(log['path'])

        # Store as "display|path" so we can extract the path later
        entries.append(f'{display}|{path}')

    input_text = '\n'.join(entries)

    try:
        # 100% width, 100% height, with 80% preview and 20% for list (showing ~10 logs)
        result = process_runner.run(
            [
                'fzf',
                '--prompt',
                f'{prompt}> ',
                '--height',
                '100%',  # Full screen
                '--layout',
                'reverse',
                '--border',
                '--preview',
                'head -100 {2}',  # Preview first 100 lines, {2} is the path after |
                '--preview-window',
                'down:80%:wrap',  # 80% height for preview, 20% for list (~10 logs)
                '--delimiter',
                '|',
                '--with-nth',
                '1',  # Only show first field (before |) in main window
                '--reverse',  # Newest (first in list) at top
            ],
            input_text=input_text,
            capture=True,
        )
    except OSError as fault:
        raise FzfFailed(f'fzf could not start: {fault}') from fault

    if result.returncode in NOTHING_CHOSEN:
        return None
    if result.returncode != 0:
        raise FzfFailed(f'fzf exited {result.returncode}: {result.stderr.strip()}')
    selected = result.stdout.strip()
    if '|' not in selected:
        raise FzfFailed(f'fzf printed {selected!r}, which is none of the offered entries')
    return selected.split('|', 1)[1]


def search_log_lines(log_path: Path) -> None:
    """Open a log file in fzf for interactive browsing with preview.

    Esc is how a person leaves the search, so fzf's no-selection statuses end it normally.

    Args:
        log_path: Path to the log to search

    Raises:
        OSError: the log cannot be read
        FzfFailed: fzf could not start, or ended with a status other than 0, 1 or 130

    Example:
        log_path = Path("/path/to/log.log")
        search_log_lines(log_path)
    """
    with log_path.open('r', encoding='utf-8', errors='replace') as f:
        lines = f.readlines()

    numbered_lines = [f'{i + 1:6d} | {line.rstrip()}' for i, line in enumerate(lines)]
    input_text = '\n'.join(numbered_lines)

    try:
        # Run fzf with preview showing context around selected line
        result = process_runner.run(
            [
                'fzf',
                '--prompt',
                f'{log_path.name}> ',
                '--height',
                '100%',
                '--layout',
                'reverse',
                '--border',
                '--preview',
                f'grep -C 5 {{1}} {log_path}',  # Show 5 lines of context
                '--preview-window',
                'down:50%:wrap',
                '--bind',
                'ctrl-/:toggle-preview',
                '--header',
                'CTRL-/: toggle preview | ESC: exit',
                '--no-sort',  # Keep original order
            ],
            input_text=input_text,
        )
    except OSError as fault:
        raise FzfFailed(f'fzf could not start: {fault}') from fault

    if result.returncode != 0 and result.returncode not in NOTHING_CHOSEN:
        raise FzfFailed(f'fzf exited {result.returncode}')
