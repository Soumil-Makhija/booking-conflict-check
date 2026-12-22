"""Strict CSV booking import and deterministic half-open interval checks."""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
import io
import os
from pathlib import Path
import re
import stat
from typing import Iterable

MAX_BYTES = 1024 * 1024
MAX_ROWS = 1000
MAX_FIELD = 200
_HEADER = ["id", "resource", "start", "end"]
_TIMESTAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)


class InputError(ValueError):
    """An input cannot be fully analyzed; no partial clean result is returned."""


@dataclass(frozen=True)
class Booking:
    id: str
    resource: str
    start: datetime
    end: datetime
    line: int


@dataclass(frozen=True)
class Conflict:
    resource: str
    first_id: str
    second_id: str
    first_line: int
    second_line: int
    overlap_start: str
    overlap_end: str


@dataclass(frozen=True)
class Report:
    bookings: int
    resources: int
    conflict_count: int
    conflicts: tuple[Conflict, ...]
    truncated: bool


def _timestamp(value: str, line: int, field: str) -> datetime:
    if not _TIMESTAMP.fullmatch(value) or value.endswith("-00:00"):
        raise InputError(f"Line {line}: {field} requires YYYY-MM-DDTHH:MM:SS[.ffffff] with Z or a known numeric offset")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError) as error:
        raise InputError(f"Line {line}: {field} has an invalid date, time, or UTC range") from error


def load_bookings(path: Path) -> tuple[Booking, ...]:
    """Read a regular UTF-8 CSV; reject the whole file if any record is invalid."""
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    with os.fdopen(descriptor, "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise InputError("Input must be a regular file")
        if info.st_size > MAX_BYTES:
            raise InputError("Input exceeds the 1 MiB limit")
        data = source.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise InputError("Input exceeds the 1 MiB limit")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise InputError("Input must be UTF-8 (optional initial BOM)") from error
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    records: list[Booking] = []
    ids: set[str] = set()
    try:
        if next(reader, None) != _HEADER:
            raise InputError("Expected exactly id,resource,start,end headers in that order")
        previous_line = reader.line_num
        for row in reader:
            line, previous_line = previous_line + 1, reader.line_num
            if not row:
                continue
            if len(records) >= MAX_ROWS:
                raise InputError("Input exceeds the 1000 booking limit")
            if len(row) != 4:
                raise InputError(f"Line {line}: expected exactly four fields")
            row = [value.strip() for value in row]
            if any(len(value) > MAX_FIELD for value in row):
                raise InputError(f"Line {line}: fields must be at most 200 characters")
            identity, resource, start_text, end_text = row
            if not identity or not resource:
                raise InputError(f"Line {line}: id and resource must be nonempty")
            if identity in ids:
                raise InputError(f"Line {line}: duplicate id")
            start = _timestamp(start_text, line, "start")
            end = _timestamp(end_text, line, "end")
            if end <= start:
                raise InputError(f"Line {line}: end must be after start")
            ids.add(identity)
            records.append(Booking(identity, resource, start, end, line))
    except csv.Error as error:
        raise InputError(f"CSV error near line {reader.line_num}: {error}") from error
    return tuple(records)


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


def find_conflicts(bookings: Iterable[Booking], max_conflicts: int = 100) -> Report:
    """Analyze validated bookings; cap example pairs without losing the exact count.

    Intervals are [start, end); touching endpoints do not intersect. Pair order
    is resource, first start/id/line, then second start/id/line. Up to 1000
    imported bookings bound worst-case pair comparisons at 499500.
    """
    if type(max_conflicts) is not int or not 1 <= max_conflicts <= 1000:
        raise ValueError("max_conflicts must be an integer from 1 to 1000")
    groups: dict[str, list[Booking]] = defaultdict(list)
    count = 0
    for booking in bookings:
        groups[booking.resource].append(booking)
        count += 1
    conflicts: list[Conflict] = []
    total = 0
    for resource in sorted(groups):
        rows = sorted(groups[resource], key=lambda row: (row.start, row.id, row.line))
        for index, first in enumerate(rows):
            for second in rows[index + 1:]:
                if second.start >= first.end:
                    break
                total += 1
                if len(conflicts) < max_conflicts:
                    conflicts.append(Conflict(resource, first.id, second.id, first.line, second.line,
                                              _utc(second.start), _utc(min(first.end, second.end))))
    return Report(count, len(groups), total, tuple(conflicts), total > len(conflicts))


def check_file(path: Path, max_conflicts: int = 100) -> Report:
    return find_conflicts(load_bookings(path), max_conflicts)
