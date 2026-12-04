# How I use the scripts

The top-level README has a complete shell example. I give each script its inputs as arguments and keep input files outside the search roots. [Runnable example](../README.md)

## Search files

I give `scan.py` a terms file with `--terms` and one or more root paths. My terms file is a nonempty JSON array of nonempty regular expressions, such as `["fixture_marker"]`. I use patterns that work in both Python and ripgrep's PCRE2 mode. I use `--detail` for counts in each matching text file. The SQLite results count matching rows per table.

I use `--list-out` with a new filename to save the matching text paths for review. The output contains one path per line. I keep the same working directory when I reuse relative paths. For a database that is still in use, I make a consistent copy with SQLite's backup facility and scan that copy.

## Review local prompts

I give `user_prompts.py` the same terms format with `--terms`. It reads supported message records under my local Claude Code and Codex profiles. I can limit prompt length with a positive `--max-len` or skip paths containing a string with `--exclude-session`. The output contains excerpts and may itself need to be kept private.

## Replace text in selected files

I give `scrub.py` a rules file with `--rules` and either individual file paths or a reviewed list via `--from-list`. Each rule pairs a Python regular expression with its replacement. The order matters because each rule reads the preceding rule's result.

```json
[["fixture_marker", "replacement"]]
```

I check the paths and replacement counts in the default preview. The explicit `--dry-run` option has the same effect. I use `--run` to replace matching regular files, including supported zstd files. The scrubber skips symbolic links with an error. It stages each changed file in the same directory and preserves the permission bits and modification time. Replacing a file creates a new inode. Hard links, ownership, access control lists and extended attributes can differ on the new file.

## Review local Codex sessions

I give `codex_purge.py` a file of complete thread IDs with `--delete-ids`. I supply `--rules` and, for transcripts to edit, a separate `--scrub-ids` file. I use one ID per line and an empty delete list when I only want to scrub transcripts. The script uses `CODEX_HOME` when set and otherwise reads the local Codex profile.

I close the profile before the preview. The tool checks its databases with lsof and stops if it finds an open database or a SQLite journal or shared-memory file. Checking rows requires SQLite 3.37 or newer. I inspect the preview and back up the entire profile before using `--run`. Deletion can affect the selected transcripts, matching index entries and database rows referencing those IDs. I check every listed table, including tables with parent or child ID columns. The tool stops if deleting a selected row could make SQLite change other rows automatically. Replacement rules apply to the selected transcripts. I review any other files separately with the scanner and file scrubber.

## Review mail

I supply the host, account, macOS Keychain service name and search values through `--host`, `--account`, `--keychain-service` and `--address`. I use printable ASCII search values. The server must support IMAP over TLS with password authentication. The search covers sender, recipient and message text in the inbox and an advertised Sent folder, or All Mail on Gmail. A preview also contacts the server. It lists the mailbox and matching message identifiers. The optional `--list` also prints headers.

I use the preview to inspect the scope. A subsequent run searches again, so messages may have arrived or moved. To request deletion I must choose `delete` and pass `--run`. The tool requires the server's UIDPLUS capability for deletion so it can expunge only the selected identifiers. A failed expunge can leave selected messages marked for deletion. Gmail accounts support preview only.
