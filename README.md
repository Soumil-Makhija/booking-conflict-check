# Booking Conflict Check

Find double bookings in a CSV export of room, equipment or other resource
reservations. Check overlaps offline, including bookings expressed in different
UTC offsets, and get source lines and exact conflict counts in text or JSON.
Python 3.11+, no runtime dependencies. Inputs are read only.

```sh
python3 -m venv .venv
# macOS/Linux; on Windows activate .venv\Scripts\activate
. .venv/bin/activate
python -m pip install .

booking-conflict-check examples/clean.csv
booking-conflict-check examples/conflicts.csv --json
booking-conflict-check reservations.csv --max-conflicts 10
# Equivalent module entry point:
python -m booking_conflict_check reservations.csv
```

Exit **0** means no conflicts, **1** means at least one conflicting pair, and
**2** means invalid input, an I/O error or invalid CLI arguments. Invalid input
rejects the entire file; a partial parse never produces a clean result.

## CSV format

Headers must be exactly `id,resource,start,end` in that order:

```csv
id,resource,start,end
morning,Room A,2026-01-10T09:00:00-08:00,2026-01-10T10:00:00-08:00
remote,Room A,2026-01-10T17:30:00Z,2026-01-10T18:30:00Z
```

These bookings overlap from **17:30 to 18:00 UTC**. The numeric UTC offset is
part of the timestamp, so timezone names or local machine settings are never
used to interpret dates.

- Use UTF-8 (optional BOM), at most 1 MiB and 1,000 bookings. Header-only files
  are valid empty schedules; empty files are invalid. Blank CSV records are
  skipped. Quoted commas, multiline fields and CRLF are supported.
- Each record must have exactly four fields. Values are trimmed and limited
  to 200 characters each. IDs must be nonempty and unique across the file;
  resource names must be nonempty. IDs/resources are case sensitive.
- Timestamps use `YYYY-MM-DDTHH:MM:SS[.ffffff]Z` or a numeric `+HH:MM`/`-HH:MM`
  offset. Fractions may have 1–6 digits. Dates and times must be valid; leap
  seconds, missing offsets, lowercase `z`, and space date/time separators are
  rejected. `-00:00` means an unknown offset and is rejected; use `Z` or
  `+00:00` for UTC. Offsets must be less than 24 hours.
- End must follow start after UTC normalization, within Python's representable
  year range 1–9999. A duration can span days. Touching endpoints are allowed.

Only bookings with exactly the same resource are compared. Intervals are
half open, `[start, end)`. Nested and identical intervals are detected. Output
pairs are deterministic: resource name, first booking's UTC start/ID/source line,
then second booking's UTC start/ID/source line. Source lines are the physical
start line of each CSV record, including multiline records.

## Reports

`--max-conflicts` limits displayed pairs (default 100, allowed 1–1000). The exact
total is always computed; `truncated` tells you when pairs were omitted. A cap
never changes a conflict exit status into success. With 1,000 bookings the
worst case is 499,500 pairs; reports remain bounded by the selected cap.

`--json` writes one JSON object on stdout:

```json
{"schema_version":1,"path":"reservations.csv","bookings":2,"resources":1,"conflict_count":1,"conflicts":[{"resource":"Room A","first_id":"morning","second_id":"remote","first_line":2,"second_line":3,"overlap_start":"2026-01-10T17:30:00.000000Z","overlap_end":"2026-01-10T18:00:00.000000Z"}],"truncated":false,"error":null}
```

On file/validation errors the counts are `null`, `conflicts` is empty,
`truncated` is false, and `error` contains a message. Text errors use stderr;
JSON file errors use stdout only. Argument errors retain argparse's stderr
output even with `--json`. Text reports quote paths, IDs and resources to
escape embedded line breaks and other control characters.

## Python and architecture

```python
from pathlib import Path
from booking_conflict_check import check_file

report = check_file(Path("reservations.csv"), max_conflicts=10)
print(report.conflict_count, report.truncated)
```

The core separates CSV loading (`load_bookings`) from pair analysis
(`find_conflicts`). The latter accepts validated `Booking` records from the
loader; direct callers must supply valid, timezone-aware positive intervals.
Only the file loader enforces file/row limits. It uses Python's strict CSV
reader, integer-microsecond datetime comparisons and a grouped, sorted pair
scan (O(n²) worst case). The CLI handles rendering and exit codes.

## Limits and validation

This checks a supplied snapshot, not a live booking system. It does not reserve
resources, merge multiple CSVs, understand capacity or recurring reservations,
consult calendars, or infer IANA timezone/DST rules. Explicit offsets are taken
as supplied; the checker cannot prove they are correct. Symlinks to regular
files are followed. Use stable files on a trusted local filesystem; concurrent
edits are not a guaranteed consistent snapshot. No automatic fixes or network
requests are made.

```sh
python -m unittest discover -s tests -v
python scripts/smoke_install.py
python -m pip check
```

Tests cover cross-offset equality, nested and touching intervals, source lines,
strict validation, bounded reporting, an independent pairwise oracle and input
immutability. CI builds and installs the wheel and checks both entry points
outside the checkout on Linux/Windows, Python 3.11/3.14. All examples are synthetic.
Future work: optional per-resource capacity and separate input merge support.
