---
name: local-privacy-sweep
description: Help the owner review personal records on a Mac. Search selected locations with the owner's terms and preview proposed changes before editing files, sessions or mail.
---

# Local privacy sweep

Agree on the folders, profiles and accounts in scope. Mail changes affect the server and can reach other devices. Store search terms and reports in a private folder outside the search roots.

Use `scripts/scan.py` to find matching files and SQLite rows. For local Claude Code or Codex prompts, use `scripts/user_prompts.py`. Check the exit status and errors before interpreting zero hits. Browser history, cloud copies and backups need their own review.

Group the results into items to keep, files to redact and whole records to remove. Show the owner the paths, session IDs or mailbox message identifiers, the replacement rules and the preview. Ask for approval of the concrete selection. If the selection changes, repeat the preview.

Use a separate, restorable backup and close the application before editing. The file scrubber and the Codex and mail tools all preview by default. Each needs an explicit `--run` for changes. Applying a batch can fail after earlier items have changed. Check the script guide for the scope of each operation. [Script guide](scripts/README.md)

After an approved change, rerun the search and inspect a few items the owner chose to keep. Report failures and any locations that still need review.
