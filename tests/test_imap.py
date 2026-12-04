"""IMAP regression tests against an in-memory server double."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import ssl
import sys
import unittest
from unittest.mock import patch, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import imap_purge as imap


class MailTests(unittest.TestCase):
    def setUp(self):
        connect = patch.object(imap.imaplib, "IMAP4_SSL")
        self.connect = connect.start()
        self.addCleanup(connect.stop)
        self.mail = self.connect.return_value.__enter__.return_value
        self.mail.login.return_value = ("OK", [])
        self.mail.capability.return_value = ("OK", [b"IMAP4rev1 UIDPLUS"])
        self.mail.list.return_value = ("OK", [b'(\\Sent) "/" Sent'])
        self.mail.select.return_value = ("OK", [b"1"])
        self.mail.response.return_value = ("UIDVALIDITY", [b"10"])
        self.mail.uid.side_effect = self.uid
        self.args = ["--host", "fixture", "--account", "fixture", "--keychain-service", "fixture",
                     "--address", 'a"b\\c']
        self.out = StringIO()

    def uid(self, command, *args):
        if command == "search":
            return "OK", [b"23 2"]
        if command == "fetch":
            return "OK", [(b"header", b"Subject: sample\r\n\r\n")]
        return "OK", []

    def invoke(self, *args):
        with patch.object(imap, "password", return_value=""), redirect_stdout(self.out), redirect_stderr(self.out):
            imap.main([*args, *self.args])

    def assert_no_changes(self):
        self.assertFalse(any(c.args[0] in ("store", "expunge") for c in self.mail.uid.call_args_list))
        self.mail.expunge.assert_not_called()

    def test_preview_modes_use_verified_tls_peek_and_quoted_search(self):
        for mode in ([], ["count"], ["delete"]):
            self.invoke(*mode, "--list")
        self.assertTrue(all(c.kwargs["readonly"] for c in self.mail.select.call_args_list))
        self.assertIn("UID 23", self.out.getvalue())
        self.assertIn("sample", self.out.getvalue())
        self.mail.uid.assert_any_call("search", None, "FROM", r'"a\"b\\c"')
        self.mail.uid.assert_any_call("fetch", b"2", "(BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])")
        context = self.connect.call_args.kwargs["ssl_context"]
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assert_no_changes()

    def test_delete_uses_only_selected_uids(self):
        self.invoke("delete", "--run")
        mutations = [c for c in self.mail.uid.call_args_list if c.args[0] in ("store", "expunge")]
        self.assertEqual(mutations, [call("store", b"2,23", "+FLAGS.SILENT", r"(\Deleted)"),
                                     call("expunge", b"2,23")] * 2)
        self.mail.expunge.assert_not_called()

    def test_gmail_and_missing_uidplus_cannot_write(self):
        for cap in (b"UIDPLUS X-GM-EXT-1", b"IMAP4rev1"):
            self.mail.capability.return_value = "OK", [cap]
            with self.assertRaises(SystemExit):
                self.invoke("delete", "--run")
            self.assert_no_changes()
        self.mail.capability.return_value = "OK", [b"X-GM-EXT-1"]
        self.mail.list.return_value = "OK", [b'(\\All) "/" "All Mail"']
        self.invoke()
        self.mail.select.assert_called_once_with(b'"All Mail"', readonly=True)

    def test_search_failure_and_changed_mailbox_abort_before_store(self):
        self.mail.uid.side_effect = [("OK", [b"2"])] * 3 + [("NO", [b"2"])]
        with self.assertRaises(SystemExit):
            self.invoke("delete", "--run")
        self.assert_no_changes()
        self.mail.uid.side_effect = self.uid
        self.mail.response.side_effect = [("UIDVALIDITY", [b"10"])] * 2 + [("UIDVALIDITY", [b"11"])]
        with self.assertRaises(SystemExit):
            self.invoke("delete", "--run")
        self.assert_no_changes()

    def test_bad_uid_list_and_empty_search(self):
        for malformed in ([b"2:*"], [None]):
            self.mail.uid.side_effect = None
            self.mail.uid.return_value = "OK", malformed
            with self.assertRaises(SystemExit):
                self.invoke("delete", "--run")
            self.assert_no_changes()
        self.mail.uid.return_value = "OK", [b""]
        self.invoke("delete", "--run")
        self.assertIn("0 matches", self.out.getvalue())
        self.assert_no_changes()

    def test_store_failure_prevents_expunge(self):
        self.mail.uid.side_effect = lambda cmd, *args: ("NO", []) if cmd == "store" else self.uid(cmd, *args)
        with self.assertRaises(SystemExit):
            self.invoke("delete", "--run")
        self.assertFalse(any(c.args[0] == "expunge" for c in self.mail.uid.call_args_list))

    def test_bad_capabilities_or_mailbox_abort(self):
        self.mail.capability.return_value = "OK", [None]
        with self.assertRaises(SystemExit):
            self.invoke("delete", "--run")
        self.mail.capability.return_value = "OK", [b"UIDPLUS"]
        self.mail.select.return_value = "NO", [b"denied"]
        with self.assertRaises(SystemExit):
            self.invoke("delete", "--run")
        self.assert_no_changes()

    def test_invalid_cli_rejected_before_connection(self):
        for args in (["--run"], ["delete", "--r"], ["delete", "--run", "--address", "  "],
                     ["--address", "line\nline"]):
            with self.assertRaises(SystemExit):
                self.invoke(*args)
        self.connect.assert_not_called()
        for option in ("--host", "--keychain-service"):
            index = self.args.index(option) + 1
            self.args[index] = " "
            with self.assertRaises(SystemExit):
                self.invoke()
            self.args[index] = "fixture"
        self.connect.assert_not_called()

    def test_folder_flags_and_mailbox_quoting(self):
        rows = [b'() "/" "\\Sent"', b'(\\sent) NIL "A \\"B\\""']
        self.assertEqual(imap.special_folder(rows, b"\\Sent"), b'"A \\"B\\""')
        with self.assertRaises(ValueError):
            imap.special_folder([(b'(\\Sent) "/" {2}', b"ab")], b"\\Sent")

    def test_keychain_preserves_password_whitespace(self):
        with patch.object(imap.subprocess, "run") as run:
            run.return_value.stdout = b"  sample  \n"
            self.assertEqual(imap.password("fixture", "fixture"), "  sample  ")
