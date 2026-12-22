"""Independent booking import and overlap behavior checks."""

import csv
from datetime import datetime, timedelta, timezone
import io
from pathlib import Path
import random
import tempfile
import unittest

from booking_conflict_check.core import InputError, check_file, find_conflicts, load_bookings


HEADER = ["id", "resource", "start", "end"]
START = "2026-12-22T10:00:00Z"
END = "2026-12-22T11:00:00Z"


def csv_text(rows, header=HEADER):
    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    if header is not None:
        writer.writerow(header)
    writer.writerows(rows)
    return output.getvalue()


def utc(value):
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


class CoreChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "bookings.csv"

    def write(self, rows, header=HEADER):
        self.path.write_text(csv_text(rows, header), encoding="utf-8", newline="")
        return self.path

    def test_header_only_is_clean_empty_schedule(self):
        report = check_file(self.write([]))
        self.assertEqual((report.bookings, report.resources, report.conflict_count), (0, 0, 0))
        self.assertEqual(report.conflicts, ())
        self.assertFalse(report.truncated)

    def test_touching_endpoints_and_separate_resources_do_not_conflict(self):
        report = check_file(self.write([
            ["a", "Room", START, END],
            ["b", "Room", END, "2026-12-22T12:00:00Z"],
            ["c", "Other", START, END],
        ]))
        self.assertEqual((report.bookings, report.resources, report.conflict_count), (3, 2, 0))

    def test_overlapping_and_enclosing_bookings(self):
        report = check_file(self.write([
            ["long", "Room", "2026-12-22T09:00:00Z", "2026-12-22T13:00:00Z"],
            ["short", "Room", START, END],
            ["later", "Room", "2026-12-22T12:00:00Z", "2026-12-22T14:00:00Z"],
        ]))
        self.assertEqual(report.conflict_count, 2)
        self.assertEqual([(c.first_id, c.second_id) for c in report.conflicts], [
            ("long", "short"), ("long", "later"),
        ])
        self.assertEqual((report.conflicts[0].overlap_start, report.conflicts[0].overlap_end),
                         ("2026-12-22T10:00:00.000000Z", "2026-12-22T11:00:00.000000Z"))

    def test_equal_instants_with_different_offsets_conflict(self):
        report = check_file(self.write([
            ["a", "Room", "2026-12-22T10:00:00+02:00", "2026-12-22T11:00:00+02:00"],
            ["b", "Room", "2026-12-22T00:30:00-08:00", "2026-12-22T01:30:00-08:00"],
        ]))
        self.assertEqual(report.conflict_count, 1)
        conflict = report.conflicts[0]
        self.assertEqual((conflict.first_id, conflict.second_id), ("a", "b"))
        self.assertEqual((conflict.overlap_start, conflict.overlap_end),
                         ("2026-12-22T08:30:00.000000Z", "2026-12-22T09:00:00.000000Z"))

    def test_fractional_seconds_have_microsecond_precision(self):
        report = check_file(self.write([
            ["a", "R", "2026-12-22T10:00:00.1Z", "2026-12-22T10:00:00.100002Z"],
            ["b", "R", "2026-12-22T10:00:00.100001Z", "2026-12-22T10:00:01Z"],
        ]))
        self.assertEqual(report.conflict_count, 1)
        self.assertEqual(report.conflicts[0].overlap_start, "2026-12-22T10:00:00.100001Z")
        self.assertEqual(report.conflicts[0].overlap_end, "2026-12-22T10:00:00.100002Z")

    def test_explicit_offsets_across_fall_back_hour_are_unambiguous(self):
        bookings = load_bookings(self.write([
            ["a", "Room", "2026-11-01T01:30:00-07:00", "2026-11-01T01:30:00-08:00"],
        ]))
        self.assertEqual(bookings[0].end - bookings[0].start, timedelta(hours=1))

    def test_resource_and_id_matching_are_trimmed_and_case_sensitive(self):
        report = check_file(self.write([
            [" a ", " Room ", START, END],
            [" A ", "Room", START, END],
            ["b", "room", START, END],
        ]))
        self.assertEqual(report.resources, 2)
        self.assertEqual([(c.first_id, c.second_id, c.resource) for c in report.conflicts], [("A", "a", "Room")])

    def test_output_order_is_resource_then_interval_then_id(self):
        report = check_file(self.write([
            ["z", "B", START, END], ["b", "A", START, END],
            ["a", "A", START, END], ["y", "B", START, END],
        ]))
        self.assertEqual([(c.resource, c.first_id, c.second_id) for c in report.conflicts],
                         [("A", "a", "b"), ("B", "y", "z")])
        self.assertEqual([(c.first_line, c.second_line) for c in report.conflicts], [(4, 3), (5, 2)])
        self.assertEqual(check_file(self.path), report)

    def test_exact_conflict_count_survives_capped_examples(self):
        rows = [[f"id-{i:03}", "R", START, END] for i in range(30)]
        report = check_file(self.write(rows), max_conflicts=7)
        self.assertEqual(report.conflict_count, 30 * 29 // 2)
        self.assertEqual(len(report.conflicts), 7)
        self.assertTrue(report.truncated)
        all_report = check_file(self.path, max_conflicts=1000)
        self.assertEqual(report.conflicts, all_report.conflicts[:7])
        self.assertFalse(all_report.truncated)

    def test_exact_cap_is_not_truncated(self):
        report = check_file(self.write([["a", "R", START, END], ["b", "R", START, END]]), max_conflicts=1)
        self.assertEqual(len(report.conflicts), 1)
        self.assertFalse(report.truncated)

    def test_invalid_example_caps_are_rejected(self):
        for cap in (0, -1, 1001, True, 1.5, "1", None):
            with self.subTest(cap=cap):
                with self.assertRaises(ValueError):
                    find_conflicts((), max_conflicts=cap)

    def test_pairwise_oracle_on_seeded_schedules(self):
        rng = random.Random(821)
        epoch = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for case in range(60):
            rows = []
            for i in range(rng.randint(1, 20)):
                start = epoch + timedelta(minutes=rng.randint(0, 60))
                end = start + timedelta(minutes=rng.randint(1, 20))
                rows.append([f"id-{i:03}", f"R{rng.randrange(3)}", utc(start), utc(end)])
            rng.shuffle(rows)
            bookings = load_bookings(self.write(rows))
            expected = {
                frozenset((left.id, right.id))
                for position, left in enumerate(bookings)
                for right in bookings[position + 1:]
                if left.resource == right.resource and max(left.start, right.start) < min(left.end, right.end)
            }
            report = find_conflicts(bookings, max_conflicts=1000)
            with self.subTest(case=case):
                self.assertEqual(report.conflict_count, len(expected))
                self.assertEqual({frozenset((c.first_id, c.second_id)) for c in report.conflicts}, expected)
                self.assertFalse(report.truncated)

    def test_utf8_bom_crlf_multiline_and_blank_rows_preserve_source_lines(self):
        rows = [["a", "Meeting,\nRoom", START, END], ["b", "Meeting,\nRoom", START, END]]
        text = csv_text(rows).replace("\n", "\r\n")
        # Insert an empty record after the header; both quoted resources span lines.
        text = text.replace("id,resource,start,end\r\n", "id,resource,start,end\r\n\r\n", 1)
        self.path.write_bytes(b"\xef\xbb\xbf" + text.encode())
        bookings = load_bookings(self.path)
        self.assertEqual([b.line for b in bookings], [3, 5])
        self.assertEqual([b.resource for b in bookings], ["Meeting,\r\nRoom"] * 2)
        report = check_file(self.path)
        self.assertEqual((report.conflicts[0].first_line, report.conflicts[0].second_line), (3, 5))

    def test_valid_inputs_are_not_modified(self):
        content = b"\xef\xbb\xbf" + csv_text([["a", "Café", START, END]]).replace("\n", "\r\n").encode()
        self.path.write_bytes(content)
        before = self.path.stat()
        check_file(self.path)
        after = self.path.stat()
        self.assertEqual(self.path.read_bytes(), content)
        self.assertEqual((after.st_mtime_ns, after.st_size), (before.st_mtime_ns, before.st_size))

    def test_empty_file_and_wrong_headers_are_rejected(self):
        for text in ("", "\ufeff", "\n", "resource,id,start,end\n", "id,resource,start,end,extra\n", "id,resource,start\n"):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(InputError):
                    load_bookings(self.path)

    def test_duplicate_ids_across_resources_are_rejected(self):
        for duplicate in ("a", " a "):
            with self.subTest(duplicate=duplicate):
                self.write([["a", "R1", START, END], [duplicate, "R2", START, END]])
                with self.assertRaisesRegex(InputError, "[Dd]uplicate"):
                    check_file(self.path)

    def test_nonempty_id_and_resource_are_required(self):
        for identity, resource in (("", "R"), (" \t", "R"), ("a", ""), ("a", " \t")):
            with self.subTest(identity=identity, resource=resource):
                self.write([[identity, resource, START, END]])
                with self.assertRaises(InputError):
                    check_file(self.path)

    def test_bad_row_shape_and_unterminated_quote_are_rejected(self):
        for text in (
            csv_text([["a", "R", START]]),
            csv_text([["a", "R", START, END, "extra"]]),
            "id,resource,start,end\n\"unterminated,R,2026-12-22T10:00:00Z,2026-12-22T11:00:00Z",
        ):
            with self.subTest(text=text[:70]):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(InputError):
                    check_file(self.path)

    def test_invalid_timestamp_formats_and_ranges_are_rejected(self):
        invalid = (
            "2026-12-22T10:00:00", "2026-12-22 10:00:00Z", "2026-12-22T10:00Z",
            "2026-12-22T10:00:00z", "2026-12-22T10:00:00+0000", "2026-12-22T10:00:00-00:00",
            "2026-12-22T10:00:00+24:00", "2026-12-22T10:00:00+00:60",
            "2026-12-22T10:00:00.1234567Z", "2026-12-22T10:00:60Z",
            "2026-12-22T24:00:00Z", "2026-02-29T10:00:00Z", "2026-13-01T10:00:00Z",
            "0000-01-01T10:00:00Z", "0001-01-01T00:00:00+23:59",
            "9999-12-31T23:59:59-23:59", "２０２６-12-22T10:00:00Z",
        )
        for value in invalid:
            with self.subTest(value=value):
                self.write([["a", "R", value, END]])
                with self.assertRaises(InputError):
                    check_file(self.path)

    def test_invalid_end_and_nonpositive_actual_duration_are_rejected(self):
        for end in (START, "2026-12-22T09:00:00Z", "invalid", "2026-12-22T11:00:00+02:00"):
            with self.subTest(end=end):
                self.write([["a", "R", START, end]])
                with self.assertRaises(InputError):
                    check_file(self.path)

    def test_late_invalid_row_does_not_return_partial_analysis(self):
        self.write([["a", "R", START, END], ["b", "R", START, END], ["bad", "R", "no-offset", END]])
        with self.assertRaisesRegex(InputError, "Line 4"):
            check_file(self.path)

    def test_field_length_uses_trimmed_unicode_characters(self):
        report = check_file(self.write([[" a ", " é" * 100, START, END]]))
        self.assertEqual(report.bookings, 1)
        self.write([["a", "é" * 201, START, END]])
        with self.assertRaises(InputError):
            load_bookings(self.path)

    def test_booking_limit_counts_nonblank_records(self):
        rows = [[f"id-{i}", "R", START, END] for i in range(1000)]
        self.write(rows)
        self.assertEqual(len(load_bookings(self.path)), 1000)
        with self.path.open("a", encoding="utf-8") as output:
            output.write("\n\n")
        self.assertEqual(len(load_bookings(self.path)), 1000)
        with self.path.open("a", encoding="utf-8") as output:
            output.write(csv_text([["extra", "R", START, END]], header=None))
        with self.assertRaisesRegex(InputError, "1000"):
            load_bookings(self.path)

    def test_byte_limit_boundary_and_one_byte_over(self):
        prefix = csv_text([["a", "R", START, END]]).encode()
        content = prefix + b"\n" * (1024 * 1024 - len(prefix))
        self.path.write_bytes(content)
        self.assertEqual(len(load_bookings(self.path)), 1)
        with self.path.open("ab") as output:
            output.write(b"\n")
        with self.assertRaisesRegex(InputError, "1 MiB"):
            load_bookings(self.path)

    def test_non_utf8_missing_file_and_directory_are_input_errors(self):
        with self.assertRaises(OSError):
            load_bookings(self.path)
        with self.assertRaises((OSError, InputError)):
            load_bookings(self.path.parent)
        self.path.write_bytes(b"\xff\xfe")
        with self.assertRaisesRegex(InputError, "UTF-8"):
            load_bookings(self.path)


if __name__ == "__main__":
    unittest.main()
