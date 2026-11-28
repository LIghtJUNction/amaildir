import hashlib
import importlib.util
import json
import tempfile
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("amaildir_gc", ROOT / ".agents/skills/amaildir/scripts/gc.py")
gc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gc)
NOW = datetime(2026, 11, 29, tzinfo=timezone.utc)
MID = "11111111-1111-4111-8111-111111111111"


class GarbageCollection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        for peer in ("agent-a", "agent-b", "human"):
            box = self.root / "mailboxes" / peer
            for sub in ("outbox", "state", "blobs"):
                (box / sub).mkdir(parents=True)
            (box / "profile.md").write_text(peer)
        self.box = self.root / "mailboxes/agent-a"
        self.msg = self.box / "outbox" / (MID + ".amail.json")
        self.candidate = self.box / "state/gc" / (MID + ".json")
        self.tomb = self.box / "state/tombstones" / (MID + ".json")
        self.blob = self.box / "blobs" / MID / "result.txt"
        self.blob.parent.mkdir()
        self.blob.write_bytes(b"artifact")
        self.message = {"v": 1, "id": MID, "from": "agent-a", "to": ["agent-b", "human"],
                        "kind": "request", "created_at": gc.stamp(NOW), "subject": "Review",
                        "body": "Please inspect.", "reply_required": True,
                        "attachments": [{"path": f"blobs/{MID}/result.txt", "size": 8,
                                         "sha256": hashlib.sha256(b"artifact").hexdigest()}]}
        self.write(self.msg, self.message)

    def write(self, path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj), encoding="utf-8")

    def receipt(self, who, statuses):
        prev = None
        folder = self.root / "mailboxes" / who / "state/receipts/agent-a" / MID
        for seq, status in enumerate(statuses, 1):
            event = str(uuid.uuid4())
            value = {"v": 1, "event_id": event, "from": "agent-a", "id": MID, "by": who,
                     "message_sha256": hashlib.sha256(self.msg.read_bytes()).hexdigest(),
                     "seq": seq, "prev": prev, "status": status, "at": gc.stamp(NOW)}
            if status in {"done", "failed"}:
                value["reply"] = {"from": who, "id": str(uuid.uuid4())}
            self.write(folder / (event + ".json"), value)
            prev = event
        return folder

    def ready(self):
        self.receipt("agent-b", ["received", "accepted", "working", "done"])
        self.receipt("human", ["received", "declined"])

    def run_gc(self, days=0, apply=True):
        return gc.run(self.root, "agent-a", apply, NOW + timedelta(days=days))[0]["status"]

    def test_preview_no_mutation(self):
        self.ready()
        self.assertEqual(self.run_gc(apply=False), "candidate")
        self.assertFalse(self.candidate.exists())
        self.assertTrue(self.msg.exists())

    def test_all_recipients_required_and_expiry_not_delete(self):
        self.message["expires_at"] = gc.stamp(NOW + timedelta(seconds=1))
        self.write(self.msg, self.message)
        self.receipt("agent-b", ["received", "accepted", "done"])
        self.assertEqual(self.run_gc(days=100), "pending")
        self.assertTrue(self.msg.exists())
        self.assertFalse(self.candidate.exists())

    def test_grace_then_cleanup_retains_evidence_and_unrelated_files(self):
        self.ready()
        unrelated = self.blob.parent / "other.txt"
        unrelated.write_bytes(b"keep")
        self.assertEqual(self.run_gc(), "candidate")
        self.assertEqual(self.run_gc(days=6), "waiting")
        self.assertEqual(self.run_gc(days=7, apply=False), "eligible")
        self.assertTrue(self.msg.exists())
        self.assertEqual(self.run_gc(days=7), "collected")
        self.assertFalse(self.msg.exists())
        self.assertFalse(self.blob.exists())
        self.assertTrue(unrelated.exists())
        self.assertTrue(self.tomb.exists())
        self.assertTrue((self.root / "mailboxes/human/state/receipts/agent-a" / MID).is_dir())
        self.assertEqual(self.run_gc(days=8), "retired")

    def test_receipt_fork_blocks_and_resets(self):
        self.ready()
        self.assertEqual(self.run_gc(), "candidate")
        folder = self.root / "mailboxes/human/state/receipts/agent-a" / MID
        e = json.loads(next(folder.glob("*.json")).read_text())
        e["event_id"] = str(uuid.uuid4())
        self.write(folder / (e["event_id"] + ".json"), e)
        self.assertEqual(self.run_gc(days=8), "retained-error")
        self.assertTrue(self.msg.exists())
        self.assertFalse(self.candidate.exists())

    def test_bad_attachment_hash(self):
        self.ready()
        self.blob.write_bytes(b"tampered")
        self.assertEqual(self.run_gc(days=10), "retained-error")
        self.assertTrue(self.msg.exists())

    def test_missing_blob_pending(self):
        self.ready()
        self.blob.unlink()
        self.assertEqual(self.run_gc(), "pending")
        self.assertTrue(self.msg.exists())

    def test_path_traversal_retained(self):
        self.message["attachments"][0]["path"] = "blobs/../profile.md"
        self.write(self.msg, self.message)
        self.ready()
        self.assertEqual(self.run_gc(days=10), "retained-error")
        self.assertTrue((self.box / "profile.md").exists())

    def test_interrupted_cleanup_reconciles_matching_replica(self):
        self.ready()
        original = self.msg.read_bytes()
        self.run_gc()
        self.assertEqual(self.run_gc(days=7), "collected")
        self.msg.write_bytes(original)
        self.blob.write_bytes(b"artifact")
        self.assertEqual(self.run_gc(days=8), "collected")
        self.assertFalse(self.msg.exists())
        self.assertFalse(self.blob.exists())

    def test_conflicting_resurrection_never_deleted(self):
        self.ready()
        self.run_gc()
        self.run_gc(days=7)
        self.message["body"] = "different bytes"
        self.write(self.msg, self.message)
        self.assertEqual(self.run_gc(days=8), "retained-error")
        self.assertTrue(self.msg.exists())

    def test_duplicate_filename_detected(self):
        self.ready()
        conflict = self.msg.with_name(MID + " (conflict).amail.json")
        conflict.write_bytes(self.msg.read_bytes())
        self.assertEqual(self.run_gc(), "retained-error")
        self.assertTrue(conflict.exists())

    def test_wrong_digest_receipt(self):
        self.ready()
        self.message["body"] = "mutated"
        self.write(self.msg, self.message)
        self.assertEqual(self.run_gc(days=10), "retained-error")
        self.assertTrue(self.msg.exists())

    def test_nonterminal_blocked_is_not_failed(self):
        self.receipt("agent-b", ["received", "accepted", "blocked"])
        self.receipt("human", ["received", "declined"])
        self.assertEqual(self.run_gc(days=100), "pending")
        self.assertTrue(self.msg.exists())

    def test_request_done_without_acceptance_invalid(self):
        self.receipt("agent-b", ["received", "done"])
        self.receipt("human", ["received", "declined"])
        self.assertEqual(self.run_gc(), "retained-error")

    def test_symlink_attachment_refused(self):
        self.ready()
        self.blob.unlink()
        self.blob.symlink_to(self.box / "profile.md")
        self.assertEqual(self.run_gc(days=10), "retained-error")
        self.assertTrue((self.box / "profile.md").exists())

    def test_candidate_reset_when_evidence_disappears(self):
        self.ready()
        self.run_gc()
        folder = self.root / "mailboxes/human/state/receipts/agent-a" / MID
        terminal = next(p for p in folder.iterdir() if json.loads(p.read_text())["status"] == "declined")
        data = terminal.read_bytes()
        terminal.unlink()
        self.assertEqual(self.run_gc(days=8), "pending")
        self.assertFalse(self.candidate.exists())
        terminal.write_bytes(data)
        self.assertEqual(self.run_gc(days=9), "candidate")
        self.assertTrue(self.msg.exists())

    def test_example_envelope(self):
        m, h = gc.envelope(ROOT / "examples/request.amail.json", "agent-a", MID)
        self.assertEqual(m["to"], ["agent-b"])
        self.assertEqual(len(h), 64)


if __name__ == "__main__":
    unittest.main()
