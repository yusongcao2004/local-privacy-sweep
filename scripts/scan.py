#!/usr/bin/env python3
"""Search files and closed SQLite databases for a list of regular expressions.

I pass a nonempty JSON array of patterns accepted by Python and ripgrep -P.
With --detail I get match counts per pattern and file. With --list-out I get
a new UTF-8 file containing one matching text-file path per line. Database
results are printed separately as "<db> table=<name> rows=<n>".
"""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import tempfile


DEFAULT_EXCLUDES = [
    "!**/node_modules/**", "!**/site-packages/**", "!**/*venv*/**", "!**/.git/**",
    "!**/pretrained/**", "!**/tokenizer*", "!**/nltk_data/**", "!**/vocab.txt",
    "!**/plugins/marketplaces/**", "!**/Subresource Filter/**", "!**/ActorSafetyLists/**",
    "!**/SafetyTips/**", "!**/vm_bundles/**",
    "!*.{png,jpg,jpeg,heic,gif,webp,mp4,mov,m4a,mp3,wav,pdf,woff,woff2,ttf,otf,dmg,iso,img}",
]
DB_SUFFIXES = (".sqlite", ".db")
DB_EXCLUDE = "!*.{sqlite,sqlite-wal,sqlite-shm,sqlite-journal,db,db-wal,db-shm,db-journal}"


def load_terms(path):
    with open(path, encoding="utf-8") as fh:
        terms = json.load(fh)
    if not isinstance(terms, list) or not terms or not all(isinstance(t, str) and t for t in terms):
        raise ValueError("terms must be a nonempty JSON array of nonempty patterns")
    try:
        return [re.compile(t) for t in dict.fromkeys(terms)]
    except (re.error, OverflowError, RecursionError) as exc:
        raise ValueError(f"invalid search pattern: {exc}") from exc


def display(value):
    """Keep terminal output on one line even for paths or text with controls."""
    return value if value.isprintable() else repr(value)


def rg(options, root, excludes):
    # With a literal "-" ripgrep reads stdin even after its end-of-options marker.
    args = ["rg", "--no-config", "--null", "--hidden", "--no-ignore-parent", "--no-ignore-global", *options]
    for pattern in excludes:
        args.extend(["-g", pattern])
    result = subprocess.run([*args, "--", "./-" if root == "-" else root], capture_output=True)
    if result.returncode not in (0, 1) or result.stderr:
        raise ValueError(result.stderr.decode(errors="replace").strip() or f"rg exited {result.returncode}")
    return result.stdout


def paths(data):
    return [os.fsdecode(p) for p in data.split(b"\0") if p]


def text_hits(root, terms, excludes, detail):
    hits = {}
    base = ["-P", "-z", "--with-filename"]
    if detail:
        for term in terms:
            raw = rg([*base, "--count-matches", "-e", term.pattern], root, excludes)
            for path, count in re.findall(rb"([^\0]+)\0(\d+)\n", raw):
                hits.setdefault(os.fsdecode(path), {})[term.pattern] = int(count)
    else:
        expressions = [arg for term in terms for arg in ("-e", term.pattern)]
        hits = dict.fromkeys(paths(rg([*base, "-l", *expressions], root, excludes)))
    return hits


def scan_sqlite(path, terms):
    """Count matching rows on a closed database without creating journal files."""
    database = Path(path).resolve(strict=True)

    def check_journals():
        for suffix in ("-wal", "-journal"):
            journal = Path(str(database) + suffix)
            if journal.exists() and journal.stat().st_size:
                raise ValueError(f"{path}: close the database or scan a consistent backup")

    check_journals()
    uri = database.as_uri() + "?mode=ro&immutable=1"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        try:
            tables = db.execute("SELECT name FROM sqlite_schema WHERE type='table' AND name NOT GLOB 'sqlite_*'")
            for (table,) in tables:
                escaped = table.replace('"', '""')
                rows = db.execute(f'SELECT * FROM "{escaped}"')
                hits = sum(any(rx.search(value) for value in row if isinstance(value, str)
                               for rx in terms) for row in rows)
                if hits:
                    print(f"{display(path)} table={display(table)} rows={hits}")
        except sqlite3.Error as exc:
            raise ValueError(f"{path}: {exc}") from exc
    check_journals()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--terms", required=True)
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--no-sqlite", action="store_true")
    ap.add_argument("--exclude", action="append", default=[], help="additional ripgrep exclusion glob")
    ap.add_argument("--list-out", help="create a new file with one matching text-file path per line")
    ap.add_argument("roots", nargs="+")
    args = ap.parse_args()
    if "" in args.exclude or "!" in args.exclude:
        ap.error("each exclusion needs a glob")

    try:
        terms = load_terms(args.terms)
        excludes = DEFAULT_EXCLUDES + [g if g.startswith("!") else "!" + g for g in args.exclude]
        for root in args.roots:
            if not (os.path.isdir(root) or os.path.isfile(root)):
                raise ValueError(f"{root}: expected an existing file or directory")

        matches = {}
        databases = set()
        zstd_available = shutil.which("zstd") is not None
        for root in dict.fromkeys(args.roots):
            if os.path.isfile(root) and root.endswith(DB_SUFFIXES):
                databases.add(root)
                hits = {}
            else:
                if os.path.isdir(root) and (not args.no_sqlite or not zstd_available):
                    entries = paths(rg(["--files"], root, excludes))
                    databases.update(p for p in entries if p.endswith(DB_SUFFIXES))
                else:
                    entries = [root]
                if not zstd_available and any(p.endswith(".zst") for p in entries):
                    raise ValueError("scanning .zst files requires zstd on PATH")
                hits = text_hits(root, terms, [*excludes, DB_EXCLUDE], args.detail)
            matches.update(hits)
            if not args.detail:
                print(f"{len(hits):6d}  {display(root)}")

        if args.detail:
            for path, counts in sorted(matches.items()):
                summary = ", ".join(f"{display(term)}×{n}" for term, n in counts.items())
                print(f"{display(path)}\t{summary}")
        if not args.no_sqlite:
            for path in sorted(databases):
                scan_sqlite(path, terms)
        if args.list_out:
            if any("\r" in path or "\n" in path for path in matches):
                raise ValueError("path list cannot represent filenames containing a line break")
            data = "".join(path + "\n" for path in sorted(matches)).encode("utf-8")
            with tempfile.NamedTemporaryFile(dir=Path(args.list_out).parent) as fh:
                fh.write(data)
                fh.flush()
                os.link(fh.name, args.list_out)  # Publish the complete list only if the name is free.
    except (OSError, ValueError, RecursionError, sqlite3.Error) as exc:
        ap.exit(1, f"scan: {display(str(exc))}\n")


if __name__ == "__main__":
    main()
