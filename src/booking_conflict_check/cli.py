"""Text/JSON reports and shell exit codes for a booking CSV."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

from .core import check_file


def _limit(value: str) -> int:
    try:
        limit = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be an integer from 1 to 1000") from error
    if not 1 <= limit <= 1000:
        raise argparse.ArgumentTypeError("must be an integer from 1 to 1000")
    return limit


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Find overlapping resource bookings in a CSV file.",
                                     epilog="Exit codes: 0 clean, 1 conflicts, 2 input/usage error.")
    parser.add_argument("path", metavar="PATH", help="UTF-8 CSV with id,resource,start,end headers")
    parser.add_argument("--json", action="store_true", dest="json_output", help="emit one JSON report")
    parser.add_argument("--max-conflicts", type=_limit, default=100, metavar="N",
                        help="display at most N pairs (1 to 1000; default 100), retaining the exact total")
    args = parser.parse_args(argv)
    try:
        report = check_file(Path(args.path), args.max_conflicts)
    except (OSError, ValueError) as error:
        if args.json_output:
            print(json.dumps({"schema_version": 1, "path": args.path, "bookings": None,
                              "resources": None, "conflict_count": None, "conflicts": [],
                              "truncated": False, "error": str(error)}))
        else:
            print(f"{json.dumps(args.path)}: error: {error}", file=sys.stderr)
        return 2
    if args.json_output:
        print(json.dumps({"schema_version": 1, "path": args.path, **asdict(report), "error": None}))
    else:
        print(f"{json.dumps(args.path)}: {report.bookings} booking(s), {report.resources} resource(s), "
              f"{report.conflict_count} conflicting pair(s)")
        for conflict in report.conflicts:
            print(f"{json.dumps(conflict.resource)}: {json.dumps(conflict.first_id)} "
                  f"(line {conflict.first_line}) overlaps {json.dumps(conflict.second_id)} "
                  f"(line {conflict.second_line}): {conflict.overlap_start} to {conflict.overlap_end}")
        if report.truncated:
            print(f"Showing {len(report.conflicts)} of {report.conflict_count} conflicting pair(s).")
    return 1 if report.conflict_count else 0
