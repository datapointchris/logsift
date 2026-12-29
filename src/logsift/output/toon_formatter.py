"""TOON formatter for LLM-optimized compact output.

Generates TOON (Token-Oriented Object Notation) output designed for Claude Code
and other AI agents. Achieves 30-60% token reduction vs JSON while maintaining
accuracy.
"""

from typing import Any

from toon_format import encode


def format_toon(analysis_result: dict[str, Any]) -> str:
    """Format analysis results as TOON for LLM consumption.

    Strips each issue's DROPPED_ISSUE_FIELDS and null fields to create compact output
    optimized for LLM agents.

    Args:
        analysis_result: Analysis results dictionary

    Returns:
        TOON string formatted for LLM agents
    """
    compact_data = prepare_for_toon(analysis_result)

    return encode(compact_data)


def prepare_for_toon(data: dict[str, Any]) -> dict[str, Any]:
    """Prepare data for TOON encoding by stripping non-actionable fields.

    Removes:
    - Each issue's DROPPED_ISSUE_FIELDS
    - Null/None fields
    - Hooks that passed

    Args:
        data: Analysis result data

    Returns:
        Compact data ready for TOON encoding
    """
    result: dict[str, Any] = {}

    if 'summary' in data:
        result['summary'] = strip_nulls(data['summary'])

    if 'stats' in data:
        result['stats'] = data['stats']

    if 'hooks' in data:
        hooks = data['hooks']
        failed_hooks = hooks.get('failed', [])
        if failed_hooks:
            # Only include failed hooks for token efficiency
            result['hooks'] = {'failed': failed_hooks}

    if 'errors' in data:
        result['errors'] = [compact_error(error) for error in data['errors']]

    if 'warnings' in data:
        result['warnings'] = [compact_error(warning) for warning in data['warnings']]

    return result


# The issue fields toon leaves out, because an agent fixing the problem acts on none of them. Every
# other field the analyzer gives an issue reaches toon. A program that needs these asks for JSON.
DROPPED_ISSUE_FIELDS = frozenset(
    {
        'pattern_name',
        'description',
        'tags',
        'file_references',
        'context_before',
        'context_after',
        'pattern_context_lines_after',
        'format',
        'timestamp',
    }
)


def compact_error(error: dict[str, Any]) -> dict[str, Any]:
    """The error or warning without the fields in DROPPED_ISSUE_FIELDS, and without nulls.

    For multi-line errors (pattern_context_lines_after is set), context_after
    is preserved as a simple list of message strings for LLM consumption.

    Args:
        error: Error/warning dictionary

    Returns:
        Compact error dictionary
    """
    compact = {k: v for k, v in error.items() if k not in DROPPED_ISSUE_FIELDS}

    if error.get('pattern_context_lines_after') and error.get('context_after'):
        context_messages = [entry.get('message', '') for entry in error['context_after'] if isinstance(entry, dict)]
        if context_messages:
            compact['context_after'] = context_messages

    return strip_nulls(compact)


def strip_nulls(data: dict[str, Any]) -> dict[str, Any]:
    """Remove None/null values from a dictionary.

    Args:
        data: Dictionary to process

    Returns:
        Dictionary with null values removed
    """
    return {k: v for k, v in data.items() if v is not None}
