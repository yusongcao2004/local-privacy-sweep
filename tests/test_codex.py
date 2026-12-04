"""Exercise the Codex CLI against private, disposable profiles."""
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent / 'scripts'))
import codex_purge


class CodexSelection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir=TESTS)
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)
        self.profile = self.work / 'store [?]'
        self.sessions = self.profile / 'sessions'
        self.sessions.mkdir(parents=True)
        (self.work / 'delete').write_text('fixture-a\n')
        (self.work / 'edit').write_text('fixture-b\n')
        (self.work / 'rules').write_text('[["marker", "edited"]]')
        self.index = self.profile / 'session_index.jsonl'
        self.db = self.profile / 'state ?.sqlite'

    def cli(self, *args, success=True):
        proc = subprocess.run([sys.executable, '-I', '-B', codex_purge.__file__,
                               '--delete-ids', 'delete', '--scrub-ids', 'edit', '--rules', 'rules', *args],
                              cwd=self.work, env={**os.environ, 'CODEX_HOME': str(self.profile)},
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode == 0, success, proc.stderr)
        self.assertNotIn('Traceback', proc.stderr)
        return proc.stdout

    def db_setup(self, sql):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript(sql)

    def test_exact_files_index_rows_and_scrub_scope(self):
        removed = self.sessions / 'rollout-2000-01-01T00-00-00-fixture-a.jsonl'
        edited = self.sessions / 'rollout-fixture-b.jsonl'
        # A longer ID, an unrelated suffix, an unrecognized extension and a non-rollout.
        ignored = [self.sessions / name for name in ('rollout-fixture-ab.jsonl', 'rollout-prefix-fixture-a.jsonl',
                   'rollout-fixture-a.jsonl.bak', 'other-fixture-a.jsonl')]
        plan = self.profile / 'plans' / 'fixture.md'
        plan.parent.mkdir()
        for path in [removed, edited, plan, *ignored]:
            path.write_bytes(b'marker\n')
        kept_index = b'{"id":"fixture-ab","title":"marker fixture-a"}\r\n'
        self.index.write_bytes(b'{"id":"fixture-a"}\n' + kept_index)
        self.db_setup('CREATE TABLE "ed""ges" (parent_id TEXT, child_id TEXT, value TEXT);'
                      'INSERT INTO "ed""ges" VALUES (\'fixture-a\', \'fixture-a\', \'remove\');'
                      'INSERT INTO "ed""ges" VALUES (\'fixture-ab\', \'keep\', \'marker\');')
        before = {p: p.read_bytes() for p in self.profile.rglob('*') if p.is_file()}
        output = self.cli()
        self.assertIn(removed.name, output)
        self.assertIn(edited.name, output)
        self.assertIn('line 1', output)
        self.assertIn('rows selected 1', output)
        self.assertIn('ed"ges', output)
        self.assertNotIn(plan.name, output)
        self.assertEqual(before, {p: p.read_bytes() for p in self.profile.rglob('*') if p.is_file()})
        self.cli('--r', success=False)
        self.assertTrue(removed.exists())
        self.cli('--run')
        self.assertFalse(removed.exists())
        self.assertEqual(edited.read_bytes(), b'edited\n')
        for file in ignored + [plan]:
            self.assertEqual(file.read_bytes(), before[file])
        self.assertEqual(self.index.read_bytes(), kept_index)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('select * from "ed""ges"').fetchall(), [('fixture-ab', 'keep', 'marker')])

    def test_preflight_guards_keep_transcript(self):
        path = self.sessions / 'rollout-fixture-a.jsonl'
        path.write_text('fixture')
        for invalid in [b'broken', b'[]', b'{"id":1}', b'\xff']:
            self.index.write_bytes(invalid)
            self.cli('--run', success=False)
            self.assertEqual(self.index.read_bytes(), invalid)
            self.assertTrue(path.exists())
        self.index.unlink()
        (self.work / 'edit').write_text('fixture-a')
        self.cli('--run', success=False)
        self.assertTrue(path.exists())
        (self.work / 'edit').write_text('')
        self.db.write_bytes(b'broken')
        self.cli('--run', success=False)
        self.assertTrue(path.exists())
        self.db.unlink()
        path.unlink()
        path.symlink_to(self.work / 'rules')
        self.cli('--run', success=False)
        self.assertTrue(path.is_symlink())
        path.unlink()
        self.index.symlink_to(self.work / 'rules')
        self.cli('--run', success=False)
        self.assertEqual(json.loads((self.work / 'rules').read_bytes()), [['marker', 'edited']])

    def test_database_guards(self):
        self.db_setup("CREATE TABLE threads (id TEXT PRIMARY KEY); INSERT INTO threads VALUES ('fixture-a');"
                      "CREATE TABLE _sqlx_extra (owner TEXT REFERENCES threads(id) ON DELETE CASCADE);"
                      "INSERT INTO _sqlx_extra VALUES ('fixture-a');")
        self.cli(success=False)
        self.cli('--run', success=False)
        self.db_setup("DROP TABLE _sqlx_extra; CREATE TRIGGER side_effect AFTER DELETE ON threads BEGIN SELECT 1; END;")
        self.cli('--run', success=False)
        self.db_setup('DROP TRIGGER side_effect;')
        sidecar = Path(str(self.db) + '-wal')
        sidecar.write_bytes(b'fixture')
        self.cli(success=False)
        self.cli('--run', success=False)
        self.assertEqual(sidecar.read_bytes(), b'fixture')
        sidecar.unlink()
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('select id from threads').fetchone(), ('fixture-a',))
            with patch.object(sqlite3, 'sqlite_version_info', (3, 36, 0)):
                with self.assertRaises(ValueError):
                    codex_purge.delete_rows(db, self.db, {'fixture-a'}, False)
        for result in (subprocess.CompletedProcess([], 1, b'', b'error'),
                       subprocess.CompletedProcess([], 0, b'1', b'')):
            with patch.object(codex_purge.subprocess, 'run', return_value=result):
                with self.assertRaises(ValueError):
                    codex_purge.check_databases([self.db])

    def test_foreign_key_failure_rolls_back(self):
        self.db_setup("CREATE TABLE threads (id TEXT PRIMARY KEY); INSERT INTO threads VALUES ('fixture-a');"
                      "CREATE TABLE extra (owner TEXT REFERENCES threads(id)); INSERT INTO extra VALUES ('fixture-a');")
        removed = self.sessions / 'rollout-fixture-a.jsonl'
        removed.write_text('fixture')
        self.cli('--run', success=False)
        self.assertTrue(removed.exists())
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('select id from threads').fetchone(), ('fixture-a',))

    def test_idle_wal_preview_and_missing_profile(self):
        self.db_setup("PRAGMA journal_mode=WAL; CREATE TABLE threads (id TEXT); INSERT INTO threads VALUES ('fixture-a');")
        before = {p.name: p.read_bytes() for p in self.profile.iterdir() if p.is_file()}
        self.assertIn('rows selected 1', self.cli())
        self.assertEqual({p.name: p.read_bytes() for p in self.profile.iterdir() if p.is_file()}, before)
        old = self.profile
        self.profile = self.work / 'missing'
        self.cli('--run', success=False)
        self.assertFalse(self.profile.exists())
        self.profile = old
        (self.work / 'linked').hardlink_to(self.db)
        self.cli('--run', success=False)
        self.assertEqual(self.db.read_bytes(), before[self.db.name])


if __name__ == '__main__':
    unittest.main()
