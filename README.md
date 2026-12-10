**Warning. These tools can permanently overwrite files and delete local sessions or server mail. I make a backup I can restore and review the listed items before I use the explicit `--run` flag.**

# Local privacy sweep

English · [简体中文](README.zh-CN.md) · [Deutsch](README.de.md)

I use these five scripts to look for text in selected files and review records I may want to remove. The scanner can search text files, compressed logs and SQLite tables. The prompt reader looks for user messages in local Claude Code and Codex histories. Each of the three scripts that changes records starts in preview mode.

## What I use

I run the scripts from the root of a fresh clone. I tested them on macOS 26.2 with Python 3.14.6, ripgrep 15.2.0 with PCRE2 support, and zstd 1.5.7. The Codex tool also uses lsof. The IMAP tool reads a generic password from the macOS Keychain and contacts the mail server I specify. The offline checks use disposable records and a simulated mailbox.

## Try it on a copy

I run this example in a shell from the repository root. It creates a temporary folder, prints one search hit, then previews one replacement. The last line checks that the original bytes survived the preview.

```sh
sample_dir=$(mktemp -d)
mkdir "$sample_dir/notes"
printf '%s\n' 'fixture_marker' > "$sample_dir/notes/sample.txt"
printf '%s\n' '["fixture_marker"]' > "$sample_dir/terms.json"
printf '%s\n' '[["fixture_marker", "replacement"]]' > "$sample_dir/rules.json"
python3 -I -B scripts/scan.py --terms "$sample_dir/terms.json" --detail "$sample_dir/notes"
python3 -I -B scripts/scrub.py --rules "$sample_dir/rules.json" "$sample_dir/notes/sample.txt"
printf '%s\n' 'fixture_marker' | cmp - "$sample_dir/notes/sample.txt"
```

I expect the replacement preview to end with `TOTAL 1 (dry run)`. I run the full offline checks with this command.

```sh
python3 -I -B tests/smoke.py
```

## How I review results

I keep my search terms, rules and reports outside the folders I scan. A search result can contain private text. When I use a write mode, I close the application first. Another process can change the selection between preview and application. A failure during a batch can leave earlier changes in place.

I check the paths that were searched and read any error output before interpreting a zero count. Ignored files, binary formats and records in other services can still contain the text. I use the script guide for input formats, search scope and the exact options that permit writing. [Script guide](scripts/README.md)
