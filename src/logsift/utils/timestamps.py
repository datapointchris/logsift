"""Timestamp parsing and formatting utilities.

Handles parsing timestamps from various formats using python-dateutil.
"""

import datetime as dt

from dateutil import parser


def parse_timestamp(timestamp_str: str) -> dt.datetime | None:
    """Parse a timestamp string in any common format.

    Args:
        timestamp_str: Timestamp string to parse

    Returns:
        datetime object or None if parsing fails
    """
    try:
        return parser.parse(timestamp_str)
    # ParserError is a ValueError, and exists only from python-dateutil 2.8.1.
    except ValueError:
        return None


def clock_time(instant: dt.datetime) -> str:
    """An instant as a person reads it: in this machine's zone, with the zone's abbreviation.

    The one formatter for a time shown to a person, so every view reads the same way. logsift
    runs on the reader's own machine, so that machine's zone is the reader's. A bare clock time
    with no zone reads as the reader's own, hours off when it was UTC. Programs read the UTC
    instant from --json instead. Pass an aware instant, since a naive one is taken as local.
    """
    return instant.astimezone().strftime('%Y-%m-%d %H:%M %Z')


def format_duration(seconds: float) -> str:
    """Format a duration in seconds to human-readable format.

    Args:
        seconds: Duration in seconds

    Returns:
        Human-readable duration string (e.g., "3m 42s")
    """
    if seconds < 60:
        return f'{seconds:.0f}s'
    elif seconds < 3600:
        minutes = int(seconds // 60)
        secs = int(seconds % 60)
        return f'{minutes}m {secs}s'
    else:
        hours = int(seconds // 3600)
        minutes = int((seconds % 3600) // 60)
        return f'{hours}h {minutes}m'
