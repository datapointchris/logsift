# Data Flow

How log analysis works internally in logsift.

## Overview

```text
Input → Parser → IssueDetector → Analyzer → Formatter → Output
```

## Detailed Pipeline

### 1. Input

Command execution or file reading:

```python
# Monitor mode: stdout and stderr as one stream, read line by line as the command prints
process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
for line in process.stdout:
    output_lines.append(line.rstrip('\n'))  # and appended to the raw log
log_content = '\n'.join(output_lines)

# Analyze mode
log_content = Path(log_file).read_text()
```

### 2. Parser

`LogParser.parse` detects each line's format on its own, so one log may mix them:

```python
for line_num, line in enumerate(log_content.splitlines(), start=1):
    if not line.strip():
        continue  # a blank line yields no entry
    line_format = self._detect_line_format(line)  # json, structured, syslog or plain
    entry = parse that line by its format
```

**Critical**: Parser preserves FULL original message content and always sets `level='INFO'` as default. It does NOT detect error/warning levels from message content - that's the IssueDetector's job.

Output: a list of dictionaries, one per non-blank line, with:

- `line_number`
- `format` (`json`, `structured`, `syslog` or `plain`)
- `message` (full original message preserved, less ANSI escapes and a leading timestamp)
- `timestamp` (if a leading ISO timestamp was found)
- `level` (explicit field from JSON/structured, or 'INFO' default)
- every field of a JSON line, and every pair of a key=value line

### 3. IssueDetector

Single-pass detection of errors, warnings, and issues using TOML patterns:

```python
errors, warnings = IssueDetector().detect_issues(log_entries, patterns)
```

Detection strategy:

- **For JSON/structured logs**: Use explicit `level` field if present
- **For plain text logs**: Apply TOML pattern regex to message content
- **Single pass**: All pattern matching happens in one iteration
- **First match wins**: custom files are tried first, then the built-in files by name with
  `common.toml` last, so its catch-alls such as `generic_error` never shadow a specific pattern

The first pattern to match a line decides it. An `info` pattern claims a benign line, so no later
catch-all reports it. `IssueDetector` in `core/detectors.py` holds the loop.

`Analyzer.__init__` loads the patterns, and detection tries them in this order:

1. Custom patterns (`$XDG_CONFIG_HOME/logsift/patterns/*.toml`, else `~/.config/logsift/patterns/*.toml`)
2. Built-in patterns (`src/logsift/patterns/defaults/*.toml`)

### 4. Analyzer

Orchestrates the analysis pipeline and enhances issues with context:

```python
analyzer = Analyzer(context_lines=2)
result = analyzer.analyze(log_content)
```

Responsibilities:

- Extract file:line references from each issue's message into `file_references`
- Add the parsed lines around each issue as `context_before` and `context_after`
- Name the pre-commit hooks the log shows passing or failing, under `hooks`
- Count errors and warnings under `stats`

Context extraction works on the parsed entries, so a blank line, which parses to nothing, is never
context:

```python
idx = position of the issue's entry in log_entries
issue['context_before'] = log_entries[max(0, idx - context_lines) : idx]
issue['context_after'] = log_entries[idx + 1 : idx + 1 + (pattern_context_lines_after or context_lines)]
```

Default: `context_lines = 2`

### 5. Formatter

`monitor` adds a `summary` of the run to the result, then the requested format renders it:

```python
if output_format == 'json':
    output = format_json(analysis_result)  # adds schema_version
elif output_format == 'toon':
    output = format_toon(analysis_result)
else:
    output = format_markdown(analysis_result)
```

`format_json` writes the document `schemas/analysis.schema.json` describes.

### 6. Output

`monitor` names the run's files before it starts the command, and writes the raw log line by line
as the command prints. Once the analysis is done it saves every format, then prints the one asked
for:

```python
log_paths = cache.create_paths(name)  # raw, json, toon and md paths sharing one stem
# ... the command runs, each line appended to log_paths['raw'] ...
log_paths['json'].write_text(format_json(analysis_result))  # likewise toon and md
print(output)
```

## Data Structures

### Log Entries, Issues and the Analysis Result

The analyzer passes plain dictionaries from stage to stage, with no dataclass for a log entry, an
issue or a result. `schemas/analysis.schema.json` is the shape the result takes once `format_json` writes it.

## Performance Characteristics

### Time Complexity

- **Parsing**: O(n) where n = number of log lines
- **Extraction**: O(n × p) where p = number of patterns
- **Context**: O(e × c) where e = errors, c = context lines
- **Formatting**: O(e) where e = errors

Total: O(n × p) dominated by pattern matching

### Space Complexity

- **Input**: O(n) - full log in memory
- **Parsed**: O(n) - one entry dictionary per non-blank line
- **Errors**: O(e) - typically e << n
- **Output**: O(e × c) - errors with context

Memory therefore grows with the log, because the whole file is read before analysis starts.

### Optimization Strategies

1. **First match decides a line** - no later pattern is tried on it
2. **Compiled regex** - Patterns compiled once at load
3. **Lazy context** - Extract context only for matched errors

Every matched error and warning is kept. No setting caps how many a log reports.

## Caching Strategy

```text
$XDG_CACHE_HOME/logsift/      # else ~/.cache/logsift/
├── raw/<stem>.log            # what a monitored command printed
├── json/<stem>.json          # its analysis, in each output format
├── toon/<stem>.toon
└── md/<stem>.md
```

`CacheManager.create_paths(name)` builds the stem as `<UTC timestamp>.<pid>-<name>`. Two runs of
one command can start in the same second, and the process id keeps their files apart. `monitor`
writes all four files. When `monitor --append` finds an earlier log, it adds to that log and saves
no analysis, because that log's analysis files belong to the earlier run. `analyze <file>` writes only the three analyses, under a stem of its own
with the log file's stem as the name. Re-analyzing a monitored run's log then leaves that run's
analysis, and the summary only `monitor` records, in place.

Nothing is cleaned automatically. `logsift logs clean` deletes raw logs older than `--days`, 90 by
default. `logsift analyzed clean` deletes the `json/`, `toon/` and `md/` analyses older than
`--days`, 30 by default.

## See Also

- [Design Principles](design-principles.md) - Why these choices
- [Pattern Matching](../concepts/pattern-matching.md) - How patterns work
