"""Offline checks for searches on synthetic trees and prompt records."""
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
# The prompt command has real profile defaults. Bind both of them to the fixture.
PROMPT_RUNNER = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
import user_prompts
user_prompts.CODEX_ROOT = Path.cwd() / "codex-fixture"
user_prompts.CLAUDE_ROOT = Path.cwd() / "claude-fixture"
user_prompts.main()
"""


class SearchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(self.temp.cleanup)
        self.work = Path(self.temp.name)
        self.terms = self.work / "terms"
        self.terms.write_text('["needle"]')
        self.notes = self.work / "notes"
        self.notes.mkdir()

    def cli(self, tool, *args, env=None, ok=True):
        if tool == "scan":
            cmd = [SCRIPTS / "scan.py"]
        else:
            cmd = ["-c", PROMPT_RUNNER, SCRIPTS]
        result = subprocess.run([sys.executable, "-I", "-B", *cmd, "--terms", self.terms, *args],
                                capture_output=True, cwd=self.work, timeout=10, env=env)
        self.assertEqual(result.returncode == 0, ok, (result.stdout, result.stderr))
        self.assertNotIn(b"Traceback", result.stderr)
        return result

    def test_invalid_inputs_and_roots(self):
        oversized_repeat = "x{" + str(1 << 40) + "}"
        for bad in ([], "", [""], [7], ["["], [oversized_repeat]):
            self.terms.write_text(json.dumps(bad))
            for tool, args in [("scan", ["notes"]), ("prompts", [])]:
                with self.subTest(bad=bad, tool=tool):
                    self.cli(tool, *args, ok=False)
        self.terms.write_text('["needle"]')
        self.terms.unlink()
        self.cli("scan", "notes", ok=False)
        self.cli("prompts", ok=False)
        self.terms.write_text('["needle"]')
        self.cli("scan", "notes", "missing", "--list-out", "partial", ok=False)
        self.assertFalse((self.work / "partial").exists())
        self.cli("scan", "missing", ok=False)
        for limit in ("0", "-1"):
            self.cli("prompts", "--max-len", limit, ok=False)
        self.cli("prompts", "--exclude-session", "", ok=False)
        self.cli("scan", "notes", "--exclude", "", ok=False)

    def test_root_counts_and_literal_paths(self):
        (self.notes / "entry").write_text("needle")
        other = self.work / "notes extra"
        other.mkdir()
        (other / "entry").write_bytes(b"needle\xff")
        (self.work / "-").write_text("needle")
        output = self.cli("scan", "notes", "notes extra", "-").stdout.splitlines()
        self.assertEqual([row.strip() for row in output], [b"1  notes", b"1  notes extra", b"1  -"])
        output = self.cli("scan", "--detail", "notes extra").stdout
        self.assertIn("needle×1".encode(), output)
        (self.notes / "entry").unlink()
        self.assertIn(b"0  notes", self.cli("scan", "notes").stdout)

    def test_path_list_cannot_destroy_or_split_files(self):
        note = self.notes / "entry"
        note.write_text("needle")
        self.cli("scan", "notes", "--list-out", note, ok=False)
        self.assertEqual(note.read_text(), "needle")
        self.cli("scan", "notes", "--list-out", "private-list")
        self.assertEqual((self.work / "private-list").stat().st_mode & 0o077, 0)
        note.rename(self.notes / "odd\nname")
        self.assertIn(b"1  notes", self.cli("scan", "notes").stdout)
        details = self.cli("scan", "notes", "--detail").stdout.splitlines()
        self.assertEqual(len(details), 1)
        self.assertIn(rb"odd\nname", details[0])
        self.cli("scan", "notes", "--list-out", "hits", ok=False)
        self.assertFalse((self.work / "hits").exists())

    def test_patterns_are_counted_per_line_and_use_their_own_flags(self):
        self.terms.write_text(json.dumps(["^needle$", "(?i)NEEDLE"]))
        (self.notes / "entry").write_text("needle\nneedle\nNEEDLE\n")
        result = self.cli("scan", "--detail", "notes")
        self.assertIn("^needle$×2".encode(), result.stdout)
        self.assertIn("(?i)NEEDLE×3".encode(), result.stdout)

    def test_interrupted_list_write_leaves_no_partial_report(self):
        (self.notes / "entry").write_text("needle")
        # Limit only this child process to a one-byte output file.
        runner = """
import resource, runpy, signal, sys
resource.setrlimit(resource.RLIMIT_FSIZE, (1, 1))
signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
runpy.run_path(sys.argv.pop(1), run_name="__main__")
"""
        before = set(self.work.iterdir())
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", runner, SCRIPTS / "scan.py",
             "--terms", self.terms, "--list-out", "partial", self.notes],
            cwd=self.work, capture_output=True, timeout=10,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"scan:", result.stderr)
        self.assertEqual(set(self.work.iterdir()), before)

    def test_sqlite_paths_identifiers_excludes_and_errors(self):
        path = self.notes / "db ?#.sqlite"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute('CREATE TABLE "sqliteXrow""set" (body TEXT)')
            db.execute('INSERT INTO "sqliteXrow""set" VALUES (?)', ("needle",))
        before = set(self.notes.iterdir())
        for root in ("notes", str(path)):
            result = self.cli("scan", "--detail", root)
            self.assertIn(b'table=sqliteXrow"set rows=1', result.stdout)
            self.assertEqual(set(self.notes.iterdir()), before)
        self.assertNotIn(b"table=", self.cli("scan", "notes", "--exclude", "*.sqlite").stdout)
        self.assertNotIn(b"table=", self.cli("scan", "--no-sqlite", path).stdout)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute('INSERT INTO "sqliteXrow""set" VALUES (?)', ("needle",))
            db.commit()
            self.cli("scan", path, ok=False)
            alias = self.work / "selected.sqlite"
            alias.symlink_to(path)
            self.cli("scan", alias, ok=False)
        path.write_bytes(b"damaged fixture")
        self.cli("scan", "--list-out", "partial", "notes", ok=False)
        self.assertFalse((self.work / "partial").exists())

    def test_compressed_errors(self):
        (self.notes / "entry.zst").write_bytes(b"bad format")
        self.cli("scan", "notes", ok=False)
        rg = shutil.which("rg")
        if not rg:
            self.fail("tests require ripgrep")
        (self.work / "rg").symlink_to(rg)
        env = {**os.environ, "PATH": str(self.work)}
        self.cli("scan", "--no-sqlite", "notes", env=env, ok=False)
        (self.work / "rg").unlink()
        self.cli("scan", "notes", env=env, ok=False)

    def test_prompt_roles_shapes_and_distinct_text(self):
        # Same prefix and spaced JSON are common in the supported record formats.
        prefix = "x" * 85
        codex = self.work / "codex-fixture" / "sessions"
        codex.mkdir(parents=True)
        lines = [
            None, {"payload": []},
            {"payload": {"role": "user", "content": [None, {"text": None}]}},
            {"payload": {"role": "user", "content": [{"type": "input_text", "text": prefix + "needle-a"}]}},
            {"payload": {"role": "user", "content": [{"type": "input_text", "text": prefix + "needle-b"}]}},
            {"payload": {"role": "user", "content": [{"text": "needle-old"}]}},
        ]
        (codex / "entry.jsonl").write_text("\n".join(map(json.dumps, lines)))
        projects = self.work / "claude-fixture"
        projects.mkdir()
        message = {"role": "user", "content": [{"type": "text", "text": "needle-c"}]}
        invalid = {"type": "assistant", "debug": {"type": "user"}, "message": message}
        entries = [invalid, {"type": "user", "message": []}, {"type": "user", "message": message}]
        # Compact metadata nested inside a non-user row must never turn it into a prompt.
        (projects / "entry.jsonl").write_text(json.dumps(invalid, separators=(",", ":")).replace("needle-c", "needle-d")
                                              + "\n" + "\n".join(map(json.dumps, entries + entries[-1:])))
        output = self.cli("prompts").stdout
        for expected in [b"needle-a", b"needle-b", b"needle-c", b"needle-old"]:
            self.assertEqual(output.count(expected), 1, output)
        self.assertNotIn(b"needle-d", output)

    def test_invalid_and_compressed_prompt_records(self):
        root = self.work / "codex-fixture" / "archived_sessions"
        root.mkdir(parents=True)
        path = root / "entry.jsonl"
        path.write_bytes(b"\xff")
        self.cli("prompts", ok=False)
        path.write_bytes(b"{")
        self.cli("prompts", ok=False)
        path.rename(root / "entry.jsonl.zst")
        self.cli("prompts", ok=False)
        zstd = shutil.which("zstd")
        if zstd:
            record = {"payload": {"role": "user", "content": [{"type": "input_text", "text": "needle-z"}]}}
            (root / "entry.jsonl.zst").write_bytes(
                subprocess.check_output([zstd, "-qc"], input=json.dumps(record).encode()))
            self.assertIn(b"needle-z", self.cli("prompts").stdout)

    def test_prompt_links_and_control_characters(self):
        projects = self.work / "claude-fixture"
        projects.mkdir()
        fixture = self.work / "other"
        entry = {"timestamp": "t\x1b[2J", "type": "user", "message": {"content": "needle\nline"}}
        fixture.write_text(json.dumps(entry))
        link = projects / "entry.jsonl"
        link.symlink_to(fixture)
        self.assertEqual(self.cli("prompts", ok=False).stdout, b"")
        link.unlink()
        fixture.rename(link)
        self.terms.write_text(json.dumps([r"needle\sline"]))
        output = self.cli("prompts").stdout
        self.assertEqual(len(output.splitlines()), 1)
        self.assertNotIn(b"\x1b", output)
        self.assertIn(rb"needle\nline", output)


if __name__ == "__main__":
    unittest.main()
