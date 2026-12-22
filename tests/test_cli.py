import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HEADER = "id,resource,start,end\n"
ROW = "a,Room,2026-01-01T17:00:00Z,2026-01-01T18:00:00Z\n"


class CLITests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.path = self.root / "bookings with spaces.csv"

    def write(self, text):
        self.path.write_text(text, encoding="utf-8", newline="")
        return self.path

    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-m", "booking_conflict_check", *map(str, args)],
                              cwd=self.root, capture_output=True, text=True, encoding="utf-8", timeout=15)

    def test_clean_text(self):
        result = self.run_cli(self.write(HEADER + ROW))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 booking(s), 1 resource(s), 0 conflicting pair(s)", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_cross_offset_conflict_json(self):
        result = self.run_cli(self.write(HEADER + ROW +
            "b,Room,2026-01-01T09:30:00-08:00,2026-01-01T10:30:00-08:00\n"), "--json")
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(set(report), {"schema_version", "path", "bookings", "resources", "conflict_count",
                                       "conflicts", "truncated", "error"})
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["conflict_count"], 1)
        conflict = report["conflicts"][0]
        self.assertEqual((conflict["first_line"], conflict["second_line"]), (2, 3))
        self.assertEqual(conflict["overlap_start"], "2026-01-01T17:30:00.000000Z")
        self.assertEqual(conflict["overlap_end"], "2026-01-01T18:00:00.000000Z")
        self.assertFalse(report["truncated"])
        self.assertIsNone(report["error"])
        self.assertEqual(result.stderr, "")

    def test_touching_and_separate_resources(self):
        result = self.run_cli(self.write(HEADER + ROW +
            "b,Room,2026-01-01T18:00:00Z,2026-01-01T19:00:00Z\n"
            "c,Other,2026-01-01T17:00:00Z,2026-01-01T18:00:00Z\n"), "--json")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["conflict_count"], 0)

    def test_cap_preserves_total_and_exit(self):
        rows = "".join(ROW.replace("a,", f"{number},", 1) for number in range(4))
        path = self.write(HEADER + rows)
        result = self.run_cli(path, "--json", "--max-conflicts", "1")
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(report["conflict_count"], 6)
        self.assertEqual(len(report["conflicts"]), 1)
        self.assertTrue(report["truncated"])
        text = self.run_cli(path, "--max-conflicts", "1")
        self.assertIn("Showing 1 of 6", text.stdout)

    def test_bad_file_json(self):
        self.path.write_bytes(b"\xff")
        result = self.run_cli(self.path, "--json")
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stderr, "")
        self.assertIsNone(report["bookings"])
        self.assertIsNone(report["conflict_count"])
        self.assertEqual(report["conflicts"], [])
        self.assertTrue(report["error"])

    def test_missing_file_text(self):
        result = self.run_cli(self.path)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, "")
        self.assertIn("error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_record_rejects_whole_file(self):
        for tail in ["b,Room,2026-02-30T17:00:00Z,2026-03-01T18:00:00Z\n",
                     "b,Room,2026-01-01T17:00:00,2026-01-01T18:00:00\n",
                     '"unfinished,Room,2026-01-01T17:00:00Z,2026-01-01T18:00:00Z\n']:
            with self.subTest(tail=tail):
                result = self.run_cli(self.write(HEADER + ROW + tail), "--json")
                self.assertEqual(result.returncode, 2)
                self.assertIsNone(json.loads(result.stdout)["bookings"])

    def test_header_only_valid_empty_schedule(self):
        result = self.run_cli(self.write(HEADER), "--json")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(json.loads(result.stdout)["bookings"], 0)

    def test_control_characters_in_names_are_quoted(self):
        self.write(HEADER + '"a\nb","Room\nA",2026-01-01T17:00:00Z,2026-01-01T18:00:00Z\n'
                   'c,"Room\nA",2026-01-01T17:00:00Z,2026-01-01T18:00:00Z\n')
        result = self.run_cli(self.path)
        self.assertEqual(result.returncode, 1)
        self.assertIn('"Room\\nA"', result.stdout)
        self.assertIn('"a\\nb"', result.stdout)
        self.assertEqual(len(result.stdout.splitlines()), 2)

    def test_read_only_bom_crlf(self):
        data = ("\ufeff" + HEADER + ROW).replace("\n", "\r\n").encode()
        self.path.write_bytes(data)
        before = self.path.stat().st_mtime_ns
        result = self.run_cli(self.path)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(self.path.read_bytes(), data)
        self.assertEqual(self.path.stat().st_mtime_ns, before)

    def test_invalid_flags_and_help(self):
        for args in [[], ["--unknown"], [str(self.path), "--max-conflicts", "0"],
                     [str(self.path), "--max-conflicts", "1001"], [str(self.path), "--max-conflicts", "nan"]]:
            with self.subTest(args=args):
                result = self.run_cli(*args)
                self.assertEqual(result.returncode, 2)
                self.assertIn("usage:", result.stderr)
        result = self.run_cli("--help")
        self.assertEqual(result.returncode, 0)
        self.assertIn("--max-conflicts", result.stdout)


if __name__ == "__main__":
    unittest.main()
