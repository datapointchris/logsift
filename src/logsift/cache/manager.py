"""The cache directory: each run's raw log and its saved analyses.

Every read, listing and deletion under the cache directory goes through CacheManager, so the name
rule, what counts as latest and what counts as stale are each defined once, here.
"""

import datetime as dt
import enum
import os
import re
from collections.abc import Iterable
from collections.abc import Mapping
from pathlib import Path

from logsift import xdg_dirs

# A saved file's stem is its UTC start time in this format, a dot and the id of the process that
# wrote it, a hyphen, then the run's name. Two runs of one command can start in the same second,
# and the process id keeps their files apart.
STAMP_FORMAT = '%Y-%m-%dT%H:%M:%S'
STAMP_LENGTH = len('2025-01-01T00:00:00')
PROCESS_TAG = re.compile(r'\.\d+')


class SavedKind(enum.StrEnum):
    """One kind of file a run saves, named as its directory under the cache.

    Each kind also carries the suffix its files take, what a message calls them, its group's row on
    the root help screen, and the language bat highlights them as. toon is close enough to YAML to read.
    """

    suffix: str
    noun: str
    group_help: str
    bat_language: str

    def __new__(cls, value: str, suffix: str, noun: str, group_help: str, bat_language: str) -> 'SavedKind':
        member = str.__new__(cls, value)
        member._value_ = value
        member.suffix = suffix
        member.noun = noun
        member.group_help = group_help
        member.bat_language = bat_language
        return member

    RAW = 'raw', '.log', 'logs', 'Show raw logs, exactly what each run printed, as stored', 'txt'
    JSON = 'json', '.json', 'JSON analyses', 'Show saved analyses as the JSON `--format json` prints, as stored', 'json'
    TOON = 'toon', '.toon', 'toon analyses', 'Show saved analyses as the toon a piped run prints, as stored', 'yaml'
    MD = 'md', '.md', 'Markdown analyses', 'Show saved analyses as the Markdown a terminal run prints, as stored', 'markdown'


def sanitize_name(name: str) -> str:
    """The run name as a file name carries it: slashes become hyphens, any other unsafe character an underscore."""
    return re.sub(r'[^\w\-.]', '_', name.lstrip('/').replace('/', '-'))


def run_name(path: Path) -> str:
    """The run name a saved file's stem carries after its start time, or the whole stem where it carries none.

    The process id after the start time is optional, so a file named with the start time alone still
    yields its run name. `analyze` names its analysis with the log file's stem as the run name, so an
    analysis of a cached run's log carries that run's whole stem.
    """
    stamp, rest = path.stem[:STAMP_LENGTH], path.stem[STAMP_LENGTH:]
    try:
        dt.datetime.strptime(stamp, STAMP_FORMAT)
    except ValueError:
        return path.stem
    if tag := PROCESS_TAG.match(rest):
        rest = rest[tag.end() :]
    return rest[1:] if rest.startswith('-') else path.stem


class CacheManager:
    """Every operation on the cache directory."""

    def __init__(self, cache_dir: Path | None = None) -> None:
        """Use cache_dir, else $XDG_CACHE_HOME/logsift, else ~/.cache/logsift, creating a directory per kind."""
        self.cache_dir = cache_dir or xdg_dirs.cache_dir()
        for kind in SavedKind:
            self.directory(kind).mkdir(parents=True, exist_ok=True)

    def directory(self, kind: SavedKind) -> Path:
        return self.cache_dir / kind

    @staticmethod
    def new_stem(name: str) -> str:
        """A stem for files this process saves now under name, which no other process writing now shares."""
        return f'{dt.datetime.now(tz=dt.UTC).strftime(STAMP_FORMAT)}.{os.getpid()}-{sanitize_name(name)}'

    def create_paths(self, name: str) -> dict[SavedKind, Path]:
        """One path per kind for a run starting now, all sharing one stem."""
        stem = self.new_stem(name)
        return {kind: self.directory(kind) / f'{stem}{kind.suffix}' for kind in SavedKind}

    def save_analysis(self, renderings: Mapping[SavedKind, str], stem: str) -> list[str]:
        """Write each rendering of an analysis under stem, in the directory of its kind.

        Returns:
            One line per file that could not be written, naming it and the reason
        """
        failures = []
        for kind, text in renderings.items():
            path = self.directory(kind) / f'{stem}{kind.suffix}'
            try:
                path.write_text(text, encoding='utf-8')
            except OSError as fault:
                failures.append(f'{path}: {fault.strerror or fault}')
        return failures

    def files(self, kind: SavedKind) -> list[Path]:
        """Every saved file of kind, most recently written first, then by name.

        A run's start time is in its name, but `monitor --append` writes to an earlier run's log, and
        that log is what a caller asking for the latest means.
        """
        found = [path for path in self.directory(kind).glob(f'*{kind.suffix}') if path.is_file()]
        return sorted(found, key=lambda path: (path.stat().st_mtime, path.name), reverse=True)

    def listing(self, kind: SavedKind) -> list[dict[str, str | int]]:
        """Each saved file of kind with its size and modification time, newest first."""
        rows: list[dict[str, str | int]] = []
        for path in self.files(kind):
            stat = path.stat()
            rows.append(
                {
                    'path': str(path),
                    'name': path.name,
                    'context': '',
                    'size_bytes': stat.st_size,
                    'modified_timestamp': int(stat.st_mtime),
                    'modified_iso': dt.datetime.fromtimestamp(stat.st_mtime, tz=dt.UTC).isoformat(),
                }
            )
        return rows

    def latest(self, kind: SavedKind, name: str | None = None) -> Path | None:
        """The most recently written file of kind, or the most recent whose run name contains name."""
        wanted = sanitize_name(name) if name else ''
        return next((path for path in self.files(kind) if wanted in run_name(path)), None)

    def latest_run(self, name: str) -> Path | None:
        """The newest raw log of the run named exactly name, which `monitor --append` adds to."""
        wanted = sanitize_name(name)
        return next((path for path in self.files(SavedKind.RAW) if run_name(path) == wanted), None)

    def stale(self, kinds: Iterable[SavedKind], days: int) -> list[Path]:
        """Every file of kinds last modified more than days ago."""
        cutoff = (dt.datetime.now(tz=dt.UTC) - dt.timedelta(days=days)).timestamp()
        stale_paths: list[Path] = []
        for kind in kinds:
            stale_paths.extend(path for path in self.files(kind) if path.stat().st_mtime < cutoff)
        return stale_paths

    def delete(self, paths: Iterable[Path]) -> list[str]:
        """Delete each path.

        Returns:
            One line per file that could not be deleted, naming it and the reason
        """
        failures = []
        for path in paths:
            try:
                path.unlink()
            except OSError as fault:
                failures.append(f'{path}: {fault.strerror or fault}')
        return failures
