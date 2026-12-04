#!/usr/bin/env python3
"""Preview selected changes in an idle local Codex profile. Add --run to apply.

--delete-ids lists complete thread IDs for rollout files, session index entries
and recognized SQLite ID columns. --scrub-ids selects rollouts to edit using
--rules. Keep a recoverable copy of the profile before changing it.
"""
import argparse
from contextlib import closing, ExitStack
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scrub import file_version, load_rules, scrub_file, write_bytes

CODEX = os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")
ID_COLUMNS = {"thread_id", "parent_thread_id", "child_thread_id", "attached_thread_parent_id",
              "parent_id", "child_id", "source_thread_id", "target_thread_id"}
ROLLOUT = re.compile(r"rollout-(?:\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2}-)?(.+)\.jsonl(?:\.zst)?")


def read_ids(path):
    if not path:
        return set()
    return {line.strip() for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()}


def regular(path):
    if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"expected a regular file with no symlinks or extra hard links: {str(path)!r}")


def raise_walk_error(error):
    raise error


def selected_rollouts(root, ids):
    for folder in (root / "sessions", root / "archived_sessions"):
        if folder.is_symlink():
            raise ValueError(f"linked rollout folder: {str(folder)!r}")
        if not folder.exists():
            continue
        for directory, _, filenames in os.walk(folder, onerror=raise_walk_error):
            for name in sorted(filenames):
                match = ROLLOUT.fullmatch(name)
                if match and match[1] in ids:
                    path = Path(directory) / name
                    regular(path)
                    yield path, match[1]


def index_change(path, ids):
    if not ids or not os.path.lexists(path):
        return None
    regular(path)
    stat = path.stat()
    kept = bytearray()
    changed = False
    with path.open("rb") as source:
        for number, line in enumerate(source, 1):
            if line.strip():
                entry = json.loads(line)
                if not isinstance(entry, dict) or not isinstance(entry.get("id"), str):
                    raise ValueError(f"unknown session index format at line {number}")
                if entry["id"] in ids:
                    print(f"delete {path.name} line {number} id={entry['id']!r}")
                    changed = True
                    continue
            kept.extend(line)
    if changed:
        return kept, stat
    return None


def check_databases(paths):
    if not paths:
        return
    for path in paths:
        regular(path)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(str(path) + suffix)
            if os.path.lexists(sidecar):
                raise ValueError(f"close the profile and let SQLite finish recovery: {str(sidecar)!r}")
    result = subprocess.run(["lsof", "-nP", "-t", *paths], capture_output=True, timeout=30)
    if result.stdout:
        raise ValueError("a profile database is open")
    if result.returncode != 1 or result.stderr:
        raise ValueError("could not establish whether the profile databases are open")


def identifier(name):
    return '"' + name.replace('"', '""') + '"'


def delete_rows(db, path, ids, run):
    db.create_function("selected_thread", 1, ids.__contains__)
    if sqlite3.sqlite_version_info < (3, 37, 0):
        raise ValueError("the profile database check requires SQLite 3.37 or newer")
    tables = [row[1] for row in db.execute('pragma main.table_list')
              if row[2] == 'table']
    triggers = {row[0].lower() for row in db.execute("select tbl_name from sqlite_schema where type='trigger'")}
    cascading = {row[2].lower() for table in tables
                 for row in db.execute(f'pragma foreign_key_list({identifier(table)})')
                 if row[6] not in ('NO ACTION', 'RESTRICT')}
    count = 0
    for table in tables:
        if table.startswith(('sqlite_', '_sqlx')):
            continue
        name = identifier(table)
        columns = [row[1] for row in db.execute(f'pragma table_info({name})')
                   if row[1].lower() in ID_COLUMNS or (table.lower(), row[1].lower()) == ('threads', 'id')]
        if not columns:
            continue
        fields = ', '.join(map(identifier, columns))
        where = ' or '.join(f'selected_thread({identifier(col)})' for col in columns)
        matches = 0
        for row in db.execute(f'select {fields} from {name} where {where}'):
            if table.lower() in triggers or table.lower() in cascading:
                raise ValueError(f"cannot isolate deletion in table {table!r} with triggers or cascading changes")
            matched = ', '.join(f'{col}={value!r}' for col, value in zip(columns, row) if value in ids)
            print(f"delete {path.name!r} table={table!r} row with {matched}")
            matches += 1
        if run and matches:
            previous = db.total_changes
            db.execute(f'delete from {name} where {where}')
            if db.total_changes - previous != matches:
                raise ValueError(f"database selection changed for {table!r}")
        count += matches
    print(f"{path.name!r}: rows selected {count}")


def sweep(args):
    root = Path(CODEX).resolve(strict=True)
    if not root.is_dir():
        raise ValueError("the profile must be an existing directory")
    delete = read_ids(args.delete_ids)
    scrub = read_ids(args.scrub_ids)
    if delete & scrub:
        raise ValueError("a thread ID occurs in both lists")
    rules = load_rules(args.rules)
    to_delete, to_edit = [], []
    for path, tid in selected_rollouts(root, delete | scrub):
        if tid in delete:
            print(f"delete rollout {str(path.relative_to(root))!r}")
            to_delete.append((path, path.stat()))
        elif n := scrub_file(str(path), rules, dry_run=True):
            print(f"scrub rollout {str(path.relative_to(root))!r}, {n} replacements")
            to_edit.append((path, path.stat()))

    index = root / 'session_index.jsonl'
    index_edit = index_change(index, delete)
    dbs = sorted(path for path in root.iterdir() if path.name.endswith('.sqlite'))
    check_databases(dbs)
    with ExitStack() as transactions:
        for path in (dbs if delete else ()):
            # immutable also suppresses creation of SQLite shared-memory files during preview.
            mode = '?mode=rw' if args.run else '?mode=ro&immutable=1'
            db = transactions.enter_context(closing(sqlite3.connect(path.as_uri() + mode, uri=True)))
            transactions.enter_context(db)
            db.execute('pragma trusted_schema=off')
            if args.run:
                db.execute('pragma foreign_keys=on')
                db.execute('begin immediate')
                db.execute('pragma defer_foreign_keys=on')
            delete_rows(db, path, delete, args.run)
            if args.run and db.execute('pragma foreign_key_check').fetchone():
                raise ValueError(f"foreign key check failed in {path.name!r}")
            if args.run and db.execute('pragma integrity_check').fetchone() != ('ok',):
                raise ValueError(f"integrity check failed in {path.name!r}")

        if args.run:
            for path, previous in to_edit + to_delete:
                regular(path)
                if file_version(path.stat()) != file_version(previous):
                    raise ValueError(f"rollout changed during run: {str(path)!r}")
            if index_edit and file_version(index.lstat()) != file_version(index_edit[1]):
                raise ValueError("session index changed during run")

    if args.run:
        if index_edit:
            write_bytes(str(index), *index_edit)
        for path, _ in to_edit:
            scrub_file(str(path), rules, dry_run=False)
        for path, _ in to_delete:
            path.unlink()
    print("done" if args.run else "dry run only; add --run to apply")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument('--delete-ids', required=True)
    ap.add_argument('--scrub-ids')
    ap.add_argument('--rules', required=True)
    ap.add_argument('--run', action='store_true')
    try:
        sweep(ap.parse_args())
    except (OSError, ValueError, re.error, sqlite3.Error, subprocess.SubprocessError) as error:
        ap.exit(1, f"error: {error}\n")


if __name__ == '__main__':
    main()
