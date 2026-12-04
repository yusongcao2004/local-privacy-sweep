#!/usr/bin/env python3
"""Preview regex replacements in selected files. Add --run to write them.

The rules file contains ordered JSON pairs of [pattern, replacement].
Files ending in .zst require zstd. Other files are read as UTF-8 with
surrogateescape to preserve unmatched bytes. Each changed file is replaced
atomically, keeping its permission bits and modification time.
"""
import argparse
import json
import os
import re
import stat
import subprocess
import sys
import tempfile


def load_rules(path):
    with open(path, encoding="utf-8") as fh:
        pairs = json.load(fh)
    if not isinstance(pairs, list):
        raise ValueError("rules must be an array of [pattern, replacement] pairs")
    rules = []
    for index, pair in enumerate(pairs, 1):
        if (not isinstance(pair, list) or len(pair) != 2 or
                not all(isinstance(s, str) for s in pair) or not pair[0]):
            raise ValueError(f"invalid pattern or replacement in rule {index}")
        try:
            pattern = re.compile(pair[0])
            pattern.sub(pair[1], "")  # Validate capture references before changing any file.
            pair[1].encode("utf-8")
        except (re.error, IndexError, UnicodeError, OverflowError, RecursionError) as exc:
            raise ValueError(f"invalid rule {index}: {exc}") from exc
        rules.append((pattern, pair[1]))
    return rules


def scrub_text(text, rules):
    """Return (new_text, number_of_replacements)."""
    total = 0
    for pattern, replacement in rules:
        text, n = pattern.subn(replacement, text)
        total += n
    return text, total


def file_version(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def write_bytes(path, data, original):
    fd, name = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "wb") as fh:
            if os.fspath(path).endswith(".zst"):
                subprocess.run(["zstd", "-qc"], input=data, stdout=fh, check=True)
            else:
                fh.write(data)
        os.chmod(name, stat.S_IMODE(original.st_mode))
        os.utime(name, ns=(original.st_atime_ns, original.st_mtime_ns))
        if file_version(os.lstat(path)) != file_version(original):
            raise OSError("file changed while preparing the replacement")
        os.replace(name, path)
    except BaseException:
        try:
            os.unlink(name)
        except FileNotFoundError:
            pass
        raise


def scrub_file(path, rules, dry_run=True):
    original = os.lstat(path)
    if not stat.S_ISREG(original.st_mode):
        raise ValueError(f"expected a regular file: {path!r}")
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as fh:
        if file_version(os.fstat(fh.fileno())) != file_version(original):
            raise OSError("file changed before reading")
        if os.fspath(path).endswith(".zst"):
            data = subprocess.run(["zstd", "-dc"], stdin=fh, capture_output=True, check=True).stdout
        else:
            data = fh.read()
    text = data.decode("utf-8", "surrogateescape")
    new_text, n = scrub_text(text, rules)
    if n and not dry_run and new_text != text:
        write_bytes(path, new_text.encode("utf-8", "surrogateescape"), original)
    return n


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--rules", required=True)
    ap.add_argument("--from-list", help="text file with one path per line")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="apply the replacements")
    mode.add_argument("--dry-run", action="store_true", help="preview only (the default)")
    ap.add_argument("files", nargs="*")
    args = ap.parse_args()
    if not args.files and not args.from_list:
        ap.error("supply file paths or --from-list")

    try:
        rules = load_rules(args.rules)
        files = list(args.files)
        if args.from_list:
            with open(args.from_list, encoding="utf-8", errors="surrogateescape") as fh:
                files.extend(path for line in fh if (path := line.rstrip("\n")))
    except (OSError, ValueError, RecursionError) as exc:
        ap.exit(1, f"error: {exc}\n")

    seen = set()
    total = 0
    failed = False
    for path in files:
        try:
            name = os.path.basename(path)
            key = (os.path.realpath(os.path.dirname(path) or ".", strict=True), name)
            if key in seen:
                continue
            seen.add(key)
            n = scrub_file(path, rules, dry_run=not args.run)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(f"error {path!r}: {exc}", file=sys.stderr)
            failed = True
            continue
        if n:
            total += n
            print(n, repr(path))
    print(f"TOTAL {total}" + ("" if args.run else " (dry run)"))
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
