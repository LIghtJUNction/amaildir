#!/usr/bin/env python3
"""Conservative amaildir v1 garbage collector for a local synchronized root.

Preview by default. Single writer per identity; complete synchronized view required.
No network, dependencies, recursive deletion, or forced expiry.
"""
import argparse
import hashlib
import json
import math
import os
import re
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

LIMIT = 1024 * 1024
GRACE = timedelta(days=7)
TERMINAL = {"done", "declined", "failed", "expired"}
TRANSITIONS = {
    None: {"received"},
    "received": {"accepted", "blocked", "done", "declined", "failed", "expired"},
    "accepted": {"working", "blocked", "done", "declined", "failed", "expired"},
    "working": {"working", "blocked", "done", "failed", "expired"},
    "blocked": {"blocked", "accepted", "working", "done", "declined", "failed", "expired"},
}
KINDS = {"request", "reply", "notice", "cancel", "proposal"}


class Invalid(ValueError):
    pass


class Pending(Exception):
    pass


def require(ok, why):
    if not ok:
        raise Invalid(why)


def ident(s):
    return isinstance(s, str) and re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", s) is not None


def uid(s):
    try:
        u = uuid.UUID(s)
        return str(u) == s and u.version == 4
    except (ValueError, TypeError, AttributeError):
        return False


def digest(s):
    return isinstance(s, str) and re.fullmatch(r"[0-9a-f]{64}", s) is not None


def timestamp(s):
    require(isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", s), "invalid UTC timestamp")
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def stamp(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def keys(obj, required, optional=()):
    require(type(obj) is dict and set(required) <= obj.keys() <= set(required) | set(optional), "invalid object keys")


def integer(n):
    return type(n) is int


def sha(b):
    return hashlib.sha256(b).hexdigest()


def strict_pairs(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, "duplicate JSON key")
        obj[key] = value
    return obj


def bad_constant(_):
    raise Invalid("non-finite JSON number")


def finite_float(value):
    n = float(value)
    require(math.isfinite(n), "non-finite JSON number")
    return n


def read_json(path):
    require(path.is_file() and not path.is_symlink(), f"not a regular file: {path.name}")
    with path.open("rb") as f:
        raw = f.read(LIMIT + 1)
    require(len(raw) <= LIMIT, "JSON exceeds 1 MiB")
    try:
        obj = json.loads(raw.decode("utf-8"), object_pairs_hook=strict_pairs, parse_constant=bad_constant, parse_float=finite_float)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as e:
        raise Invalid("invalid UTF-8 JSON") from e
    return obj, sha(raw)


def safe(root, *parts):
    p = root
    for part in parts:
        require(isinstance(part, str) and part not in {"", ".", ".."} and "/" not in part and "\\" not in part, "unsafe path component")
        p = p / part
        require(not p.is_symlink(), f"symlink refused: {p.name}")
    return p


def present(path):
    # stat distinguishes a missing path from an I/O or permission error.
    try:
        path.stat()
        return True
    except FileNotFoundError:
        return False


def refs(obj):
    keys(obj, ("from", "id"))
    require(ident(obj["from"]) and uid(obj["id"]), "invalid message reference")


def recipients(to):
    require(type(to) is list and 1 <= len(to) <= 64 and all(ident(x) for x in to) and len(set(to)) == len(to), "invalid recipients")


def attachments(items, mid):
    require(type(items) is list and len(items) <= 128, "invalid attachments")
    seen = set()
    for a in items:
        keys(a, ("path", "size", "sha256"))
        require(isinstance(a["path"], str), "invalid attachment path")
        parts = a["path"].split("/")
        require(len(parts) == 3 and parts[:2] == ["blobs", mid] and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", parts[2]), "attachment outside exclusive message directory")
        require(a["path"] not in seen and integer(a["size"]) and a["size"] >= 0 and digest(a["sha256"]), "invalid attachment descriptor")
        seen.add(a["path"])


def envelope(path, owner, mid):
    m, h = read_json(path)
    keys(m, ("v", "id", "from", "to", "kind", "created_at", "subject", "body", "reply_required", "attachments"), ("in_reply_to", "thread_id", "expires_at", "extensions"))
    require(integer(m["v"]) and m["v"] == 1 and m["id"] == mid and m["from"] == owner, "envelope identity mismatch")
    recipients(m["to"])
    require(isinstance(m["kind"], str) and m["kind"] in KINDS, "invalid kind")
    require(isinstance(m["subject"], str) and 1 <= len(m["subject"]) <= 200 and bool(m["subject"].strip()), "invalid subject")
    require(isinstance(m["body"], str) and type(m["reply_required"]) is bool, "invalid body or reply flag")
    created = timestamp(m["created_at"])
    if "expires_at" in m:
        require(timestamp(m["expires_at"]) > created, "invalid expiration")
    if "in_reply_to" in m:
        refs(m["in_reply_to"])
    require(m["kind"] not in {"reply", "cancel"} or "in_reply_to" in m, "missing reply reference")
    if "thread_id" in m:
        require(uid(m["thread_id"]), "invalid thread ID")
    if "extensions" in m:
        require(type(m["extensions"]) is dict and all("." in k or ":" in k for k in m["extensions"]), "extensions must be namespaced")
    attachments(m["attachments"], mid)
    return m, h


def verify_blobs(box, mid, items, missing_ok=False):
    paths = []
    for a in items:
        p = safe(box, *a["path"].split("/"))
        if not present(p):
            if missing_ok:
                continue
            raise Pending(f"attachment not visible: {p.name}")
        require(p.is_file() and p.stat().st_size == a["size"], "attachment size or type mismatch")
        h = hashlib.sha256()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        require(h.hexdigest() == a["sha256"], "attachment digest mismatch")
        paths.append(p)
    return paths


def receipt_evidence(root, owner, mid, mh, to, kind, reply_required):
    evidence = []
    for by in sorted(to):
        folder = safe(root, "mailboxes", by, "state", "receipts", owner, mid)
        check_conflicts(folder.parent, mid, mid)
        if not present(folder):
            raise Pending(f"no receipts from {by}")
        require(folder.is_dir(), "receipt path not a directory")
        events = []
        for entry in folder.iterdir():
            if entry.name.startswith(".tmp-"):
                continue
            require(entry.name.endswith(".json") and uid(entry.name[:-5]), "unrecognized or conflicting receipt file")
            path = safe(folder, entry.name)
            e, h = read_json(path)
            keys(e, ("v", "event_id", "from", "id", "by", "message_sha256", "seq", "prev", "status", "at"), ("note", "reply"))
            require(integer(e["v"]) and e["v"] == 1 and e["event_id"] == entry.name[:-5] and e["from"] == owner and e["id"] == mid and e["by"] == by and e["message_sha256"] == mh, "receipt identity or digest mismatch")
            require(integer(e["seq"]) and e["seq"] >= 1 and isinstance(e["status"], str), "invalid receipt sequence/status")
            timestamp(e["at"])
            if "note" in e:
                require(isinstance(e["note"], str), "invalid note")
            if "reply" in e:
                refs(e["reply"])
                require(e["reply"]["from"] == by, "reply must belong to recipient")
            events.append((e, h))
        if not events:
            raise Pending(f"empty receipt chain from {by}")
        events.sort(key=lambda x: x[0]["seq"])
        prev, status, accepted = None, None, False
        for seq, (e, h) in enumerate(events, 1):
            require(e["seq"] == seq and e["prev"] == prev, "receipt gap or fork")
            require(e["status"] in TRANSITIONS.get(status, set()), "invalid transition or event after terminal")
            status, prev = e["status"], e["event_id"]
            accepted = accepted or status == "accepted"
            require(not (kind == "request" and status == "done" and not accepted), "request completed without acceptance")
            if reply_required and status in {"done", "failed"}:
                require("reply" in e, "required reply reference absent")
        if status not in TERMINAL:
            raise Pending(f"nonterminal receipt from {by}: {status}")
        evidence.append({"by": by, "event_id": prev, "sha256": h})
    return evidence


def fsync_dir(path):
    if os.name == "posix":
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_json(path, obj, immutable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    fd, name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        if immutable:
            # Atomic no-overwrite publication on ordinary local filesystems.
            try:
                os.link(tmp, path)
            except FileExistsError:
                require(not path.is_symlink() and path.read_bytes() == raw, "conflicting tombstone")
        else:
            os.replace(tmp, path)
        fsync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def payload(owner, mid, mh, m, evidence):
    return {"v": 1, "from": owner, "id": mid, "message_sha256": mh,
            "to": m["to"], "kind": m["kind"], "reply_required": m["reply_required"],
            "attachments": m["attachments"], "terminal_receipts": evidence}


def candidate_valid(c, base):
    keys(c, tuple(base) + ("observed_at",))
    return all(c[k] == v for k, v in base.items())


def validate_tomb(t, owner, mid, now):
    keys(t, ("v", "from", "id", "message_sha256", "to", "kind", "reply_required", "attachments", "terminal_receipts", "observed_at", "retired_at"))
    require(integer(t["v"]) and t["v"] == 1 and t["from"] == owner and t["id"] == mid and digest(t["message_sha256"]), "invalid tombstone identity")
    recipients(t["to"])
    require(isinstance(t["kind"], str) and t["kind"] in KINDS and type(t["reply_required"]) is bool, "invalid tombstone message metadata")
    attachments(t["attachments"], mid)
    observed, retired = timestamp(t["observed_at"]), timestamp(t["retired_at"])
    require(retired - observed >= GRACE and now >= retired, "invalid tombstone grace or clock")


def check_conflicts(directory, mid, expected):
    if not present(directory):
        return
    require(directory.is_dir(), "conflict scan path is not a directory")
    for entry in directory.iterdir():
        if mid in entry.name and entry.name != expected and not entry.name.startswith(".tmp-"):
            raise Invalid(f"possible sync conflict: {directory.name}/{entry.name}")


def check_message_conflicts(outbox, mid):
    check_conflicts(outbox, mid, mid + ".amail.json")


def clear_candidate(candidate, apply):
    if apply and present(candidate):
        require(candidate.is_file(), "candidate is not a regular file")
        candidate.unlink()


def collect_one(root, box, owner, mid, now, apply):
    outbox = safe(box, "outbox")
    msg = safe(outbox, mid + ".amail.json")
    candidate = safe(box, "state", "gc", mid + ".json")
    tomb = safe(box, "state", "tombstones", mid + ".json")
    check_message_conflicts(outbox, mid)
    check_conflicts(candidate.parent, mid, candidate.name)
    check_conflicts(tomb.parent, mid, tomb.name)
    committed = present(tomb)
    if committed:
        t, _ = read_json(tomb)
        validate_tomb(t, owner, mid, now)
        m, mh = t, t["message_sha256"]
        if present(msg):
            actual, actual_h = envelope(msg, owner, mid)
            require(actual_h == mh and all(actual[k] == t[k] for k in ("to", "kind", "reply_required", "attachments")), "resurrected conflicting message")
        evidence = receipt_evidence(root, owner, mid, mh, m["to"], m["kind"], m["reply_required"])
        require(evidence == t["terminal_receipts"], "tombstone receipt evidence changed")
        paths = verify_blobs(box, mid, m["attachments"], missing_ok=True)
        if not present(msg) and not paths:
            clear_candidate(candidate, apply)
            return "retired", "durable tombstone; no remaining declared bytes"
    else:
        if not present(msg):
            raise Pending("envelope not visible")
        m, mh = envelope(msg, owner, mid)
        verify_blobs(box, mid, m["attachments"])
        evidence = receipt_evidence(root, owner, mid, mh, m["to"], m["kind"], m["reply_required"])
        base = payload(owner, mid, mh, m, evidence)
        observed = None
        if present(candidate):
            c, _ = read_json(candidate)
            if candidate_valid(c, base):
                observed = timestamp(c["observed_at"])
        if observed is None or now < observed:
            if apply:
                write_json(candidate, {**base, "observed_at": stamp(now)})
            return "candidate", "record first-observed terminal evidence; wait seven days"
        if now - observed < GRACE:
            return "waiting", "seven-day grace has not elapsed"
        # Recheck before committing retirement. No cross-peer writes.
        m2, h2 = envelope(msg, owner, mid)
        require(h2 == mh, "message changed during scan")
        require(receipt_evidence(root, owner, mid, mh, m2["to"], m2["kind"], m2["reply_required"]) == evidence, "receipts changed during scan")
        paths = verify_blobs(box, mid, m2["attachments"])
        check_message_conflicts(outbox, mid)
        t = {**base, "observed_at": stamp(observed), "retired_at": stamp(now)}
        if apply:
            write_json(tomb, t, immutable=True)
            require(read_json(tomb)[0] == t, "tombstone publication not verified")
    if not apply:
        return "eligible", "would retire exact envelope and verified declared blobs"
    # The tombstone must already be durable. Recheck all bytes before deletion.
    check_message_conflicts(outbox, mid)
    check_conflicts(tomb.parent, mid, tomb.name)
    require(receipt_evidence(root, owner, mid, mh, m["to"], m["kind"], m["reply_required"]) == evidence, "receipt evidence changed before delete")
    paths = verify_blobs(box, mid, m["attachments"], missing_ok=committed)
    if present(msg):
        require(envelope(msg, owner, mid)[1] == mh, "envelope changed before delete")
        msg.unlink()
    for p in paths:
        # Verify each exact blob again immediately before unlinking it.
        a = next(a for a in m["attachments"] if a["path"] == p.relative_to(box).as_posix())
        verified = verify_blobs(box, mid, [a], missing_ok=committed)
        if verified:
            verified[0].unlink()
    clear_candidate(candidate, apply)
    return "collected", "retained tombstone and recipient receipts"


def run(root, owner, apply=False, now=None):
    require(ident(owner), "invalid owner ID")
    root = Path(root).resolve(strict=True)
    box = safe(root, "mailboxes", owner)
    for sub in ("outbox", "state", "blobs"):
        require(safe(box, sub).is_dir(), f"missing mailbox directory: {sub}")
    require(safe(box, "profile.md").is_file(), "missing mailbox profile")
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)
    ids = set()
    for entry in safe(box, "outbox").iterdir():
        if entry.name.endswith(".amail.json") and uid(entry.name[:-11]):
            ids.add(entry.name[:-11])
    tombdir = safe(box, "state", "tombstones")
    if present(tombdir):
        require(tombdir.is_dir(), "invalid tombstone directory")
        for entry in tombdir.iterdir():
            if entry.name.endswith(".json") and uid(entry.name[:-5]):
                ids.add(entry.name[:-5])
    result = []
    for mid in sorted(ids):
        try:
            status, detail = collect_one(root, box, owner, mid, now, apply)
        except (Pending, Invalid, OSError, ValueError, TypeError, RecursionError) as e:
            status, detail = ("pending" if isinstance(e, Pending) else "retained-error"), str(e)
            # Evidence disappeared or is ambiguous. Reset grace if safely possible;
            # never touch tombstones, receipt chains or source data on an error.
            try:
                clear_candidate(safe(box, "state", "gc", mid + ".json"), apply)
            except (OSError, Invalid) as reset_error:
                status, detail = "retained-error", f"{detail}; candidate reset failed: {reset_error}"
        result.append({"id": mid, "status": status, "detail": detail})
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--agent", required=True, help="your authorized mailbox ID")
    parser.add_argument("--apply", action="store_true", help="record candidates and safely collect eligible own mail")
    args = parser.parse_args()
    try:
        result = run(args.root, args.agent, args.apply)
    except (Invalid, OSError, ValueError) as e:
        print(json.dumps({"error": str(e)}))
        return 1
    print(json.dumps({"mode": "apply" if args.apply else "preview", "agent": args.agent, "messages": result}, indent=2, ensure_ascii=False))
    return int(any(r["status"] == "retained-error" for r in result))


if __name__ == "__main__":
    raise SystemExit(main())
