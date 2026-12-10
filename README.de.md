**Warnung. Diese Tools können Dateien dauerhaft überschreiben und lokale Sessions oder Mails auf dem Server löschen. Ich lege ein Backup an, das ich wiederherstellen kann, und prüfe die aufgelisteten Einträge, bevor ich das explizite Flag `--run` verwende.**

# Local privacy sweep

[English](README.md) · [简体中文](README.zh-CN.md) · Deutsch

Ich nutze diese fünf Skripte, um in ausgewählten Dateien nach Text zu suchen und Einträge zu prüfen, die ich eventuell entfernen will. Der Scanner kann Textdateien, komprimierte Logs und SQLite-Tabellen durchsuchen. Der Prompt-Leser sucht in den lokalen Verläufen von Claude Code und Codex nach Nutzernachrichten. Jedes der drei Skripte, die Einträge ändern, startet im Vorschaumodus.

## Was ich verwende

Ich führe die Skripte im Wurzelverzeichnis eines frischen Klons aus. Getestet habe ich sie unter macOS 26.2 mit Python 3.14.6, ripgrep 15.2.0 mit PCRE2-Unterstützung und zstd 1.5.7. Das Codex-Tool nutzt außerdem lsof. Das IMAP-Tool liest ein generisches Passwort aus dem macOS-Schlüsselbund und verbindet sich mit dem Mailserver, den ich angebe. Die Offline-Checks verwenden Wegwerf-Einträge und ein simuliertes Postfach.

## An einer Kopie ausprobieren

Ich führe dieses Beispiel in einer Shell im Wurzelverzeichnis des Repositorys aus. Es legt einen temporären Ordner an, gibt einen Suchtreffer aus und zeigt dann eine Ersetzung in der Vorschau. Die letzte Zeile prüft, dass die ursprünglichen Bytes die Vorschau unverändert überstanden haben.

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

Ich erwarte, dass die Vorschau der Ersetzung mit `TOTAL 1 (dry run)` endet. Die vollständigen Offline-Checks starte ich mit diesem Befehl.

```sh
python3 -I -B tests/smoke.py
```

## Wie ich die Ergebnisse prüfe

Meine Suchbegriffe, Regeln und Berichte liegen außerhalb der Ordner, die ich scanne. Ein Suchergebnis kann privaten Text enthalten. Wenn ich einen Schreibmodus nutze, schließe ich vorher die Anwendung. Ein anderer Prozess kann die Auswahl zwischen Vorschau und Ausführung verändern. Ein Fehler mitten in einem Batch kann frühere Änderungen bestehen lassen.

Bevor ich einen Zählerstand von null deute, prüfe ich die durchsuchten Pfade und lese jede Fehlerausgabe. Ignorierte Dateien, Binärformate und Einträge in anderen Diensten können den Text trotzdem enthalten. Für Eingabeformate, Suchbereich und die genauen Optionen, die Schreiben erlauben, nutze ich die Anleitung zu den Skripten. [Anleitung zu den Skripten](scripts/README.md)
