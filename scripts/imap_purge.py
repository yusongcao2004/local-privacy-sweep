#!/usr/bin/env python3
"""Preview IMAP matches by mailbox and UID. Add --list to include headers.

Only delete --run changes mail. It requires UIDPLUS and expunges the UIDs
found in this run. Gmail's All Mail supports preview only. Supply your own
TLS server, account, macOS Keychain service and address search terms.
"""
import argparse
import email
import email.policy
import imaplib
import re
import ssl
import subprocess


def password(account, service):
    result = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-a", account, "-s", service, "-w"],
        capture_output=True, check=True, timeout=10)
    return result.stdout.decode().removesuffix("\n")


def quoted(value):
    if not value.strip() or not value.isascii() or not value.isprintable():
        raise ValueError("the account and search terms must contain printable ASCII text")
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def checked(response, operation):
    status, data = response
    if status != "OK":
        raise ValueError(f"{operation} failed ({status})")
    return data


def special_folder(rows, flag):
    for row in rows:
        # Keep the server's quoted mailbox name (including escaped characters).
        line = row[0] if isinstance(row, tuple) else row
        if not isinstance(line, bytes):
            continue
        flags, separator, tail = line.partition(b") ")
        if not separator or flag.lower() not in flags.lstrip(b"(").lower().split():
            continue
        match = re.fullmatch(rb'(?:NIL|"(?:\\.|[^"\\])*") ("(?:\\.|[^"\\])*"|[^\s"{}]+)', tail)
        if not match or isinstance(row, tuple):
            raise ValueError("unsupported LIST response for special mailbox")
        return match[1]
    return None


def select_box(mail, box, readonly):
    checked(mail.select(box, readonly=readonly), "mailbox selection")
    _, data = mail.response("UIDVALIDITY")
    if len(data) != 1 or not isinstance(data[0], bytes) or not re.fullmatch(rb"[1-9][0-9]*", data[0]):
        raise ValueError("missing or invalid mailbox UIDVALIDITY")
    return data[0]


def show_header(mail, uid):
    data = checked(mail.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (DATE FROM SUBJECT)])"), "header fetch")
    for item in data:
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], bytes):
            header = email.message_from_bytes(item[1], policy=email.policy.default)
            print("  ", *(repr(str(header.get(key, ""))[:40]) for key in ("Date", "From", "Subject")))
            return
    raise ValueError("message header unavailable")


def sweep(mail, args, terms):
    checked(mail.login(quoted(args.account), password(args.account, args.keychain_service)), "login")
    capability_data = checked(mail.capability(), "CAPABILITY")
    if not capability_data or not all(isinstance(line, bytes) and line for line in capability_data):
        raise ValueError("invalid CAPABILITY response")
    capabilities = b" ".join(capability_data).upper().split()
    gmail = b"X-GM-EXT-1" in capabilities
    if args.run and (gmail or b"UIDPLUS" not in capabilities):
        raise ValueError("deletion requires UIDPLUS on a non-Gmail server")

    rows = checked(mail.list(), "LIST")
    if gmail:
        boxes = [special_folder(rows, b"\\All")]
        if not boxes[0]:
            raise ValueError("the server did not advertise All Mail")
    else:
        sent = special_folder(rows, b"\\Sent")
        boxes = [b"INBOX"]
        if sent and sent.strip(b'"').upper() != b"INBOX":
            boxes.append(sent)

    selections = []
    for box in boxes:
        validity = select_box(mail, box, readonly=True)
        uids = set()
        for term in terms:
            for field in ("FROM", "TO", "TEXT"):
                data = checked(mail.uid("search", None, field, term), "UID SEARCH")
                if len(data) != 1 or not isinstance(data[0], bytes):
                    raise ValueError("invalid UID SEARCH result")
                uids.update(data[0].split())
        if any(not re.fullmatch(rb"[1-9][0-9]*", uid) for uid in uids):
            raise ValueError("invalid message UID")
        ordered = sorted(uids, key=int)
        print(f"{box.decode()}: {len(ordered)} matches")
        for uid in ordered:
            print("  UID", uid.decode())
            if args.list:
                show_header(mail, uid)
        if ordered:
            selections.append((box, validity, b",".join(ordered)))

    if args.run:
        for box, validity, selected in selections:
            if select_box(mail, box, readonly=False) != validity:
                raise ValueError("mailbox UIDVALIDITY changed before deletion")
            checked(mail.uid("store", selected, "+FLAGS.SILENT", r"(\Deleted)"), "UID STORE")
            checked(mail.uid("expunge", selected), "UID EXPUNGE")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("mode", choices=["count", "delete"], nargs="?", default="count")
    ap.add_argument("--account", required=True)
    ap.add_argument("--keychain-service", required=True)
    ap.add_argument("--address", action="append", required=True)
    ap.add_argument("--host", required=True)
    ap.add_argument("--list", action="store_true", help="print date/from/subject for each match")
    ap.add_argument("--run", action="store_true", help="apply the delete mode")
    args = ap.parse_args(argv)
    if args.run and args.mode != "delete":
        ap.error("--run requires delete mode")
    if not args.host.strip() or not args.keychain_service.strip():
        ap.error("the host and Keychain service must be nonempty")
    try:
        terms = [quoted(address) for address in args.address]
        quoted(args.account)
        with imaplib.IMAP4_SSL(args.host, ssl_context=ssl.create_default_context(), timeout=40) as mail:
            sweep(mail, args, terms)
    except (OSError, ValueError, imaplib.IMAP4.error, subprocess.SubprocessError) as exc:
        ap.exit(1, f"mail error: {exc}\n")


if __name__ == "__main__":
    main()
