"""Exercise installed entry points from outside the checkout, with no PYTHONPATH."""

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    checkout = Path(__file__).resolve().parents[1]
    console = Path(sysconfig.get_path("scripts")) / (
        "booking-conflict-check.exe" if os.name == "nt" else "booking-conflict-check")
    require(console.is_file(), f"Console script missing: {console}")
    environment = dict(os.environ)
    environment.pop("PYTHONPATH", None)
    environment.pop("PYTHONHOME", None)
    with tempfile.TemporaryDirectory(prefix="booking-check-smoke-") as directory:
        root = Path(directory)

        def run(command, code):
            result = subprocess.run(command, cwd=root, env=environment, capture_output=True,
                                    text=True, encoding="utf-8", timeout=15)
            require(result.returncode == code,
                    f"Expected exit {code}, got {result.returncode}: {result.stdout} {result.stderr}")
            require(not result.stderr, f"Unexpected stderr: {result.stderr}")
            return json.loads(result.stdout)

        imported = run([sys.executable, "-I", "-c",
            "import hashlib,json,pathlib,booking_conflict_check.core as c,booking_conflict_check.cli as cli; "
            "print(json.dumps({m.__name__.split('.')[-1]:{'path':str(pathlib.Path(m.__file__).resolve()),"
            "'sha':hashlib.sha256(pathlib.Path(m.__file__).read_bytes()).hexdigest()} for m in (c,cli)}))"], 0)
        for name, metadata in imported.items():
            require(not Path(metadata["path"]).is_relative_to(checkout / "src"), "Imported checkout")
            require(metadata["sha"] == hashlib.sha256(
                (checkout / "src/booking_conflict_check" / (name + ".py")).read_bytes()).hexdigest(),
                f"Installed {name} differs from source")

        header = "id,resource,start,end\n"
        clean = root / "clean bookings.csv"
        clean.write_bytes(("\ufeff" + header +
            "a,Room,2026-01-01T09:00:00-08:00,2026-01-01T10:00:00-08:00\n"
            "b,Room,2026-01-01T18:00:00Z,2026-01-01T19:00:00Z\n").replace("\n", "\r\n").encode())
        overlap = root / "overlap.csv"
        overlap.write_text(header + "\n".join(
            f"{identity},Room,2026-01-01T17:00:00Z,2026-01-01T18:00:00Z"
            for identity in ("a", "b", "c")), encoding="utf-8")
        invalid = root / "invalid.csv"
        invalid.write_bytes(b"\xff")
        empty = root / "empty.csv"
        empty.write_text(header, encoding="utf-8")
        paths = [clean, overlap, invalid, empty]
        before = [(path.read_bytes(), path.stat().st_mtime_ns) for path in paths]
        module = [sys.executable, "-I", "-m", "booking_conflict_check"]
        commands = [
            ([str(console), str(clean), "--json"], 0, 0),
            (module + [str(clean), "--json"], 0, 0),
            ([str(console), str(overlap), "--json"], 1, 3),
            (module + [str(overlap), "--json", "--max-conflicts", "1"], 1, 3),
            (module + [str(invalid), "--json"], 2, None),
            ([str(console), str(root / "missing.csv"), "--json"], 2, None),
            (module + [str(empty), "--json"], 0, 0),
        ]
        for command, code, count in commands:
            report = run(command, code)
            require(report["schema_version"] == 1 and report["conflict_count"] == count,
                    "Incorrect result schema/count")
            if "--max-conflicts" in command:
                require(report["truncated"] and len(report["conflicts"]) == 1, "Cap lost exact total")
        require(before == [(path.read_bytes(), path.stat().st_mtime_ns) for path in paths],
                "An input was modified")
    print("Installed wheel verified: 7 CLI cases passed outside checkout; inputs unchanged.")


if __name__ == "__main__":
    main()
