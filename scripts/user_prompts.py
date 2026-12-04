#!/usr/bin/env python3
"""List matching user text from supported Claude Code and Codex session files.

I supply a JSON pattern list with --terms. I can exclude paths containing a
given string with --exclude-session or change the length limit with --max-len.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from scan import display, load_terms

CODEX_ROOT = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
CLAUDE_ROOT = Path.home() / ".claude" / "projects"


def records(path):
    if path.suffix == ".zst":
        result = subprocess.run(["zstd", "-dc", "--", str(path)], capture_output=True, check=True)
        lines = result.stdout.split(b"\n")
    else:
        with path.open("rb") as fh:
            yield from parse_lines(fh, path)
        return
    yield from parse_lines(lines, path)


def parse_lines(lines, path):
    for number, line in enumerate(lines, 1):
        if line.strip():
            try:
                entry = json.loads(line.decode("utf-8"))
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: invalid UTF-8 or JSON") from exc
            if isinstance(entry, dict):
                yield entry


def session_files(root, source):
    def on_error(exc):
        if exc.filename != str(root) or not isinstance(exc, FileNotFoundError):
            raise exc

    if root.is_symlink():
        raise ValueError(f"{root}: session folder is a symbolic link")
    for folder, dirs, names in os.walk(root, onerror=on_error):
        if source == "CLAUDE" and "subagents" in dirs:
            dirs.remove("subagents")
        suffixes = (".jsonl", ".jsonl.zst") if source == "CODEX" else (".jsonl",)
        for name in sorted(names):
            if name.endswith(suffixes):
                yield Path(folder, name)


def user_text(entry, source):
    if source == "CODEX":
        message = entry.get("payload")
        if not isinstance(message, dict) or message.get("role") != "user":
            return
    else:
        message = entry.get("message")
        if entry.get("type") != "user" or not isinstance(message, dict) or message.get("role", "user") != "user":
            return
    content = message.get("content")
    if isinstance(content, str):
        yield content
    elif isinstance(content, list):
        text_types = (None, "text", "input_text") if source == "CODEX" else ("text",)
        texts = [p["text"] for p in content if isinstance(p, dict)
                 and p.get("type") in text_types and isinstance(p.get("text"), str)]
        if source == "CODEX":
            yield from texts
        else:
            yield " ".join(texts)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--terms", required=True)
    ap.add_argument("--exclude-session", action="append", default=[])
    ap.add_argument("--max-len", type=int, default=1500)
    args = ap.parse_args()
    if args.max_len <= 0:
        ap.error("--max-len must be positive")
    if "" in args.exclude_session:
        ap.error("each session exclusion needs a nonempty string")

    roots = [(CODEX_ROOT / "sessions", "CODEX"), (CODEX_ROOT / "archived_sessions", "CODEX"),
             (CLAUDE_ROOT, "CLAUDE")]
    seen = set()
    try:
        terms = load_terms(args.terms)
        for root, source in roots:
            for path in session_files(root, source):
                if any(s in str(path) for s in args.exclude_session):
                    continue
                if path.is_symlink() or not path.is_file():
                    raise ValueError(f"{path}: expected a regular session file")
                for entry in records(path):
                    for text in user_text(entry, source):
                        if not text or len(text) > args.max_len or text in seen:
                            continue
                        if text.startswith("<") or "AGENTS.md" in text[:300] or "<environment_context" in text[:300]:
                            continue
                        match = next((m for rx in terms if (m := rx.search(text))), None)
                        if match:
                            seen.add(text)
                            stamp = entry.get("timestamp")
                            stamp = stamp[:19] if isinstance(stamp, str) else ""
                            print(f"{source} {display(stamp)} | {display(match.group(0))} | {display(text[:160])}")
    except (ValueError, OSError, RecursionError, subprocess.CalledProcessError) as exc:
        ap.exit(1, f"user_prompts: {display(str(exc))}\n")


if __name__ == "__main__":
    main()
