"""Regression checks for the file scrubber. Every target is disposable."""

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))
import scrub


class ScrubTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(scratch.cleanup)
        self.work = Path(scratch.name)
        self.target = self.work / "-sample 'file'.txt"
        self.original = b"\xffx\xfe"
        self.target.write_bytes(self.original)
        self.rules = self.work / "rules.json"
        self.rules.write_text('[["x", "xx"]]', encoding="utf-8")

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-I", "-B", scrub.__file__, "--rules", self.rules, *args],
            cwd=self.work, text=True, capture_output=True, timeout=10,
        )

    def test_only_full_run_flag_writes(self):
        for args in [(), ("--dry-run",), ("--ru",), ("--run", "--dry-run")]:
            with self.subTest(args=args):
                result = self.cli(*args, "--", self.target.name)
                self.assertEqual(result.returncode == 0, args in [(), ("--dry-run",)])
                if result.returncode == 0:
                    self.assertIn("TOTAL 1 (dry run)", result.stdout)
                self.assertEqual(self.target.read_bytes(), self.original)
        self.assertEqual(scrub.scrub_file(self.target, scrub.load_rules(self.rules)), 1)
        self.assertEqual(self.target.read_bytes(), self.original)

    def test_apply_mixed_bytes_once_and_keep_timestamps(self):
        old = 1_600_000_000_123_456_789
        os.utime(self.target, ns=(old, old))
        stamps = self.target.stat()
        listing = self.work / "files.txt"
        listing.write_text(self.target.name + "\n", encoding="utf-8")
        sibling = Path(str(self.target) + ".scrubtmp")
        sibling.write_bytes(b"keep")
        result = self.cli("--run", "--from-list", listing, self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("TOTAL 1", result.stdout)
        self.assertEqual(self.target.stat().st_mtime_ns, stamps.st_mtime_ns)
        self.assertEqual(self.target.read_bytes(), b"\xffxx\xfe")
        self.assertEqual(sibling.read_bytes(), b"keep")

    def test_reject_bad_targets_and_report_failure(self):
        link = self.work / "alias"
        link.symlink_to(self.target)
        broken = self.work / "damaged.zst"
        broken.write_bytes(b"this is not compressed")
        for path in [link, self.work, self.work / "missing", broken]:
            with self.subTest(path=path):
                result = self.cli("--run", path)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.target.read_bytes(), self.original)
        self.assertEqual(broken.read_bytes(), b"this is not compressed")
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertNotEqual(self.cli("--from-list", self.work / "missing").returncode, 0)

    def test_invalid_rules_stop_before_writing(self):
        for value in [None, [["(" * 2000, ""]], ["xy"], [["", "y"]], [["x", 1]], [["(", ""]], [["x", r"\2"]]]:
            with self.subTest(value=value):
                self.rules.write_text(json.dumps(value), encoding="utf-8")
                result = self.cli("--run", self.target)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(self.target.read_bytes(), self.original)

    def test_failed_or_stale_replacement_leaves_no_temporary(self):
        original_stat = self.target.stat()
        before = set(self.work.iterdir())
        with patch.object(scrub.os, "replace", side_effect=OSError("cannot replace")):
            with self.assertRaises(OSError):
                scrub.write_bytes(self.target, b"changed", original_stat)
        self.assertEqual(self.target.read_bytes(), self.original)
        self.target.write_bytes(b"edited elsewhere")
        with self.assertRaises(OSError):
            scrub.write_bytes(self.target, b"changed", original_stat)
        self.assertEqual(self.target.read_bytes(), b"edited elsewhere")
        self.assertEqual(set(self.work.iterdir()), before)
