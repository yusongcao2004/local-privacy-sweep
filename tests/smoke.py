"""Offline smoke checks using disposable files next to this script."""

import json
import os
from contextlib import closing
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest


TEST_DIR = Path(__file__).resolve().parent
SCRIPTS = TEST_DIR.parent / "scripts"
TOOLS = ("scan", "scrub", "user_prompts", "codex_purge", "imap_purge")


def cli(work, tool, *args):
    result = subprocess.run(
        [sys.executable, "-I", "-B", SCRIPTS / (tool + ".py"), *args],
        cwd=work, capture_output=True, text=True, timeout=30,
        env={**os.environ, "RIPGREP_CONFIG_PATH": ""},
    )
    if result.returncode:
        raise RuntimeError(f"{tool} exited {result.returncode}\n{result.stderr}")
    return result.stdout


def check_codex_purge(work):
    profile = work / "fixture-profile"
    profile.mkdir()
    sessions = profile / "sessions"
    sessions.mkdir()
    removed = sessions / "rollout-fixture-remove.jsonl"
    kept = sessions / "rollout-fixture-keep.jsonl"
    removed.write_text('{"id":"fixture-remove"}\n', encoding="utf-8")
    kept.write_text('{"id":"fixture-keep"}\n', encoding="utf-8")
    index = profile / "session_index.jsonl"
    index.write_bytes(removed.read_bytes() + kept.read_bytes())
    (work / "ids.txt").write_text("fixture-remove\n", encoding="utf-8")
    db_path = profile / "state_0.sqlite"
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT)")
        db.executemany("INSERT INTO threads VALUES (?, ?)", [
            ("fixture-remove", "first"), ("fixture-keep", "ordinary"),
        ])

    command = [sys.executable, "-I", "-B", SCRIPTS / "codex_purge.py",
               "--delete-ids", "ids.txt", "--rules", "rules.json"]
    options = dict(cwd=work, env={**os.environ, "CODEX_HOME": str(profile)},
                   text=True, timeout=30)
    before = {p: p.read_bytes() for p in (db_path, removed, kept, index)}
    preview = subprocess.check_output(command, **options)
    assert "rows selected 1" in preview, preview
    for path, data in before.items():
        assert path.read_bytes() == data, path
    subprocess.run([*command, "--run"], check=True, **options)
    assert not removed.exists()
    assert kept.read_bytes() == before[kept]
    assert index.read_bytes() == before[kept]
    with closing(sqlite3.connect(db_path)) as db:
        assert list(db.execute("SELECT id, title FROM threads")) == [("fixture-keep", "ordinary")]
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    print("PASS Codex fixture preview, selected deletion and database integrity")


def main():
    with tempfile.TemporaryDirectory(prefix="sweep-smoke-", dir=TEST_DIR) as scratch:
        work = Path(scratch)
        for tool in TOOLS:
            assert "usage:" in cli(work, tool, "--help"), tool
        print("PASS help for all five scripts")

        marker = "fixture_marker"
        (work / "terms.json").write_text(json.dumps([marker]), encoding="utf-8")
        (work / "rules.json").write_text(json.dumps([[marker, "edited"]]), encoding="utf-8")
        files = work / "files"
        files.mkdir()
        note = files / "note.txt"
        original = (marker + "\n" + marker + "\n").encode()
        note.write_bytes(original)
        note.chmod(0o640)
        os.utime(note, (1_600_000_000, 1_600_000_000))
        (files / "other.txt").write_text("unrelated", encoding="utf-8")
        db = sqlite3.connect(files / "sample.sqlite")
        try:
            with db:
                db.execute("CREATE TABLE notes (body TEXT)")
                db.executemany("INSERT INTO notes VALUES (?)", [(marker,), ("ordinary",)])
        finally:
            db.close()

        compressed = files / "compressed.txt.zst"
        zstd = shutil.which("zstd")
        if zstd:
            compressed.write_bytes(subprocess.check_output([zstd, "-q", "-c"], input=original))
        output = cli(work, "scan", "--terms", "terms.json", "--detail", "--list-out", "hits.txt", "files")
        hits = (work / "hits.txt").read_text(encoding="utf-8").splitlines()
        assert "files/note.txt" in hits and "files/other.txt" not in hits, hits
        assert f"files/note.txt\t{marker}×2" in output, output
        assert "sample.sqlite table=notes rows=1" in output, output
        print("PASS text scan, path list and SQLite row count")

        assert "TOTAL 2" in cli(work, "scrub", "--rules", "rules.json", "--dry-run", note)
        assert note.read_bytes() == original
        assert "TOTAL 2" in cli(work, "scrub", "--run", "--rules", "rules.json", note)
        expected = b"edited\nedited\n"
        assert note.read_bytes() == expected
        assert note.stat().st_mode & 0o777 == 0o640
        assert note.stat().st_mtime == 1_600_000_000
        print("PASS scrub preview, replacement, mode and modification time")

        if zstd:
            assert "files/compressed.txt.zst" in hits, hits
            assert "TOTAL 2" in cli(work, "scrub", "--run", "--rules", "rules.json", compressed)
            assert subprocess.check_output([zstd, "-dc", compressed]) == expected
            print("PASS compressed scan and replacement")
        else:
            print("SKIP compressed scan and replacement (zstd unavailable)")

        check_codex_purge(work)


if __name__ == "__main__":
    main()
    suite = unittest.defaultTestLoader.discover(str(TEST_DIR))
    if not unittest.TextTestRunner().run(suite).wasSuccessful():
        raise SystemExit(1)
