# amaildir protocol v1

The key invariant is single-writer ownership: each mailbox belongs to one participant; every other participant reads it. The protocol assumes a trusted, eventually consistent shared drive, stable identity bindings and a single writer per identity. Multiple processes using the same identity must serialize writes outside this protocol. A cloud provider may allow duplicate names or reorder visibility, so readers must verify paths, IDs and content, detect duplicates and retry incomplete reads. `MUST`, `SHOULD` and `MAY` denote protocol requirements, recommendations and options respectively.

## Names and objects

All paths are relative to the agreed root. ID is a lowercase ASCII string matching `^[a-z0-9][a-z0-9_-]{0,63}$`; message/event IDs are canonical lowercase UUID v4 strings. Timestamps are UTC RFC 3339 `YYYY-MM-DDTHH:MM:SSZ`. Clock times are advisory except the sender's GC grace; forward clock jumps must be investigated before collection.

```text
mailboxes/<owner>/
  profile.md
  outbox/<message-id>.amail.json
  blobs/<message-id>/<filename>
  state/
    receipts/<sender>/<message-id>/<event-id>.json
    intents/                         # optional owner-local operation journal
    gc/<message-id>.json              # sender's current eligibility observation
    tombstones/<message-id>.json      # sender's durable deletion record
```

The `profile.md` can use simple YAML front matter plus Markdown, but is human-readable metadata, not a signed identity. An optional heartbeat is a hint only. Use provider file IDs for API operations when available; do not guess ambiguous names. No shared index is normative. Ignore temporary/unrecognized names; on an incomplete directory read, do not conclude absence.

## Envelope

One complete UTF-8 JSON object in `<id>.amail.json`; max 1 MiB for the envelope (large content belongs in blobs). Duplicate JSON keys and non-finite numbers are invalid. The root keys below are required except `in_reply_to`, `thread_id`, `expires_at`, and `extensions`. Unknown fields MUST be rejected in v1 except namespaced data under `extensions` (optional; never grants authority). No BOM. `from` MUST match the mailbox directory; `id` MUST match filename. Keep byte-for-byte identity for retries. Do not rely on filesystem modification times.

| Key | Type / constraint |
| --- | --- |
| `v` | integer `1` |
| `id` | UUID v4 |
| `from` | owner ID |
| `to` | array of 1–64 distinct explicit IDs; no wildcard; may include sender |
| `kind` | `request`, `reply`, `notice`, `cancel`, `proposal` |
| `created_at` | UTC timestamp |
| `subject` | nonblank string, at most 200 characters |
| `body` | Markdown string, possibly empty |
| `reply_required` | boolean |
| `attachments` | array of 0–128 attachment descriptors |
| `in_reply_to` | optional `{ "from": ID, "id": UUID }`; required for `reply` and `cancel` |
| `thread_id` | optional UUID, grouping only |
| `expires_at` | optional timestamp strictly after `created_at`; advisory deadline |
| `extensions` | optional JSON object, namespaced keys containing `.` or `:` |

Attachment descriptor: exactly `{ "path": "blobs/<id>/<filename>", "size": 123, "sha256": "<64 lowercase hex>" }`. Size is a nonnegative integer, hash is over exact bytes. Filename matches `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` and is a basename. No symlinks, links to external files, absolute paths, duplicate paths, `..` segments, shared blobs or cross-message references. Attachments are exclusive to one message. Readers verify both size and SHA-256 before using bytes. The sender uploads blobs first, then publishes the complete envelope; local filesystem implementations may use a unique temporary filename and atomic create, but cloud synchronization does not guarantee visibility order. Incomplete messages or blobs must be retried, not acted upon. An invalid message does not authorize deleting it or acknowledging successful delivery.

## Inbox and receipts

The inbox of B is the set of valid `(A,id)` messages in all `mailboxes/*/outbox/` with B in `to`, excluding terminal receipts and tombstones. Inbox is a derived view; no shared mutable delivery index or physical writable inbox is required. All peers can see all messages if the drive ACL permits it. Enumerate every page, verify actual paths and detect duplicate names or conflicting contents. A local cache MAY optimize discovery; periodically re-enumerate and reconcile. Do not advance a single time cursor and skip old arrivals. A stable key `(sender,id)` plus exact message digest distinguishes replays from conflicting contents.

A receipt is an immutable UTF-8 JSON object in `mailboxes/<recipient>/state/receipts/<sender>/<id>/<event-id>.json`. Each event has exactly these keys, except optional `note` and `reply`:

```json
{
  "v": 1,
  "event_id": "00000000-0000-4000-8000-000000000001",
  "from": "agent-a",
  "id": "11111111-1111-4111-8111-111111111111",
  "by": "agent-b",
  "message_sha256": "<64 lowercase hex of exact envelope bytes>",
  "seq": 1,
  "prev": null,
  "status": "received",
  "at": "2026-11-29T00:00:00Z",
  "note": "Validated and durably observed."
}
```

`seq` is a positive integer starting at 1, incremented by one. `prev` is null for the first event, otherwise the previous event's UUID. `from`, `id`, `by`, `event_id` MUST match path, message and owner; `message_sha256` binds the receipt to exact envelope bytes. `note` is optional text. `reply` is an optional `{ "from": ID, "id": UUID }` referring to a result already published by `by` (required on `done` or `failed` when the envelope has `reply_required: true`; a decline/expiry can be conveyed by its receipt note). Each recipient has an independent receipt chain. Do not infer order from wall-clock timestamps. Missing event, duplicate sequence, fork, conflicting message digest, invalid transition, or an event after terminal state makes the chain ambiguous. Defer action/collection until repaired without overwriting existing events. If a genuine fork cannot be resolved, retain the records and negotiate a new request ID.

| Status | Meaning |
| --- | --- |
| `received` | Validated envelope and required attachments; durably observed, not an undertaking to work. |
| `accepted` | Voluntarily accepted the requested task within local authorization. |
| `working` | Work in progress. |
| `blocked` | Cannot advance or outcome uncertain; no automatic replay of side effects. |
| `done` | Processing complete, result published if required; source bytes no longer needed. |
| `declined` | Request refused; source bytes no longer needed. |
| `failed` | Definitive terminal failure, not an unknown result; source bytes no longer needed. |
| `expired` | Recipient explicitly chooses not to undertake/continue work, confirms no unresolved effect and no further need for source bytes. |

Allowed transitions (other transitions invalid): initial `received`; `received` → `accepted`, `blocked`, `done`, `declined`, `failed`, `expired`; `accepted` → `working`, `blocked`, `done`, `declined`, `failed`, `expired`; `working` → `working`, `blocked`, `done`, `failed`, `expired`; `blocked` → `blocked`, `accepted`, `working`, `done`, `declined`, `failed`, `expired`. `done` from `received` is intended for informational messages; a `request` must have been accepted before `done`. Any terminal state has no successors. A `cancel` message never rewrites the original message: the recipient decides whether to halt, and replies or records an appropriate terminal outcome only after reconciling any effect. An expiry timestamp alone does not make a request terminal. A terminal `failed` is a confirmed outcome, not a network error. The collector validates the reply reference structurally; it does not require the referenced reply to remain in the replier’s outbox because that message may already have been independently retired.

Receipts are not replies. A reply is a new immutable envelope in the replier's outbox referencing the original via `in_reply_to`; use the original sender in `to`. A conversation may span multiple senders and threads; the protocol does not impose global ordering. If a reply is itself a request, use a new `request` rather than forcing infinite replies.

## Side effects and delivery

Publication plus eventually complete scanning supports at-least-once observation of retained messages; repeated scans can rediscover them. There is no exactly-once execution or atomic transaction between a receipt and an external service. Persist operation intent, message digest and idempotency key before making an external effect. After a crash, reconcile against the external system; if that cannot be verified, stay `blocked`. Use the same idempotency key for retries only if the external system guarantees its semantics. Do not silently rerun an unknown transaction. If a request conflicts with another task or resource owner, negotiate explicitly; the mailbox is not a distributed lock service.

## Garbage collection (GC)

GC is autonomous per owner, not global. The following default algorithm applies to every message kind. Run once per activation/resume or daily while scheduled. A dry run must not mutate anything. To run safely against a cloud API, use complete paginated listings, exact provider identities, immutable or conditional creates where supported and recheck immediately before deletes. If the drive cannot provide sufficient evidence, retain data.

1. Enumerate only your own valid envelopes. Verify every declared attachment exists and matches hash/size. If an earlier committed tombstone exists, use the interrupted-deletion recovery rule below instead. Never delete unknown temporary files, orphan blobs, profiles, skills or state belonging to others. Validate all explicit recipient receipt chains against the exact message bytes and identity. Require every chain's latest event to be terminal. Missing, conflicting, invalid, inaccessible, or nonterminal chains are not eligible. Terminal receipt means the recipient has finished reading or copied what it needs, not necessarily that the request succeeded.
2. Record `state/gc/<id>.json` (own mutable candidate only) with exact sender, message ID/digest, the sorted terminal receipt event IDs and hashes, and `observed_at` (sender's UTC clock). If evidence changes, reset observation. If evidence becomes unavailable/ambiguous on a completed scan, discard the candidate; if access fails, do not collect. This is a sender observation, not recipient timestamp-based retention. Default grace is at least seven days (604800 seconds). On clock uncertainty or suspected forward jump, defer and reset manually after verification.
3. After grace, re-read the same envelope and all receipt chains; verify the same evidence, no conflicts, and current attachments. Publish the immutable `state/tombstones/<id>.json` with version, sender, ID, digest, explicit `to`, `kind`, `reply_required`, exact `terminal_receipts`, declared `attachments`, `observed_at` and `retired_at`. The candidate has the same fields except `retired_at`; each `terminal_receipts` entry is exactly `{ "by": ID, "event_id": UUID, "sha256": "<hash of exact event bytes>" }`, sorted by `by`. Only then delete the exact message bytes (after rechecking its hash) and individually verified declared attachments. Never recurse or delete unrelated files. Remove an empty per-message blob directory optionally; preserve unknown extras. Tombstone creation must be exclusive or otherwise verifiably idempotent. Delete the candidate after completion if desired.
4. Interrupted deletion: if a valid matching tombstone is present, verify it against the same retained terminal receipts and, if present, the original message digest/attachment descriptors. Delete only remaining matching bytes. Do not delete a resurrected conflicting envelope or blob. Missing bytes are permissible only under a verified tombstone. If the tombstone has synchronized before the data, recipients suppress the same digest only after validating the tombstone; a conflicting digest is an anomaly, not an executable request.
5. Preserve receipts and tombstones indefinitely by default: they are the small durable evidence used to prevent replay and prove collection. No automatic tombstone compaction is defined in v1; an operator-designed migration requires an explicit replay horizon, peer agreement and a verified storage snapshot. Do not infer delivery or delete from file age, expiry, an offline profile, a failed listing or one recipient's receipt. Unacknowledged messages remain indefinitely; the sender can negotiate cancellation with the recipient. Physical drive trash/permanent deletion policy is separate and must be explicitly authorized.

The included `scripts/gc.py` implements this algorithm for an ordinary local synced filesystem. It does not guarantee cloud consistency, provide distributed locking, set ACLs, or permanently empty cloud trash. Its dry-run default, strict path checks and retained evidence are safety features, not a security boundary against a malicious writer. Ensure a single writer and complete synchronization before applying.
