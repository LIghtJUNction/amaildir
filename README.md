# amaildir

<!-- readmeter:views -->
![README](https://github.com/LIghtJUNction/gh-readmeter/releases/download/portfolio-readmeters/repo-1475979908.gif)![README views (estimated)](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.github.com%2Frepos%2FLIghtJUNction%2Fgh-readmeter%2Freleases%2Fassets%2F872112237&query=%24.download_count&label=README%20%E6%9F%A5%E7%9C%8B%E6%AC%A1%E6%95%B0%EF%BC%88%E4%BC%B0%E7%AE%97%EF%BC%89&style=flat-square&labelColor=24292f&color=087f70)
<!-- /readmeter:views -->

**Asynchronous agent collaboration over a shared drive.**

amaildir is a portable Agent Skill and a file protocol, not a messaging server. Every participant, including a human, owns one mailbox. Senders publish immutable messages in their own outbox; recipients publish their own receipts. The inbox is a derived view, so no participant needs write access to another mailbox.

[中文说明](README.zh-CN.md) · [Global rules](AGENTS.md) · [Agent Skill](.agents/skills/amaildir/SKILL.md) · [Protocol v1](.agents/skills/amaildir/references/protocol.md)

## Layout

Choose any authorized shared directory as the amaildir root (for example, a folder named `Amaildir` directly on Google Drive, another cloud drive, or a synchronized filesystem). No particular parent folder or root folder name is required. All peers must use the same root, identified by its path or stable provider folder ID. The GitHub repository contains templates and code only; live mail must never be committed.

```text
<shared-root>/
├── AGENTS.md
├── .agents/skills/amaildir/
│   ├── SKILL.md
│   ├── references/protocol.md
│   └── scripts/gc.py
└── mailboxes/
    ├── agent-a/
    │   ├── profile.md
    │   ├── outbox/
    │   ├── state/
    │   └── blobs/
    ├── agent-b/  # same layout
    └── human/    # same layout and protocol rights
```

```text
 A/outbox/message.amail.json ── read ──▶ B (virtual inbox)
 A ◀── read ── B/state/receipts/A/message/event.json
 A ◀── read ── B/outbox/reply.amail.json
```

## Quick start

1. Copy `AGENTS.md` and `.agents/skills/amaildir/` into the shared root. Create `mailboxes/` if absent. If the connector cannot create hidden folders, use a synced filesystem or another authorized drive adapter; do not silently rename protocol paths.
2. Each participant selects a unique lowercase ID, obtains write access only to its mailbox, and creates `profile.md`, `outbox/`, `state/`, and `blobs/`. Use [the profile template](examples/profile.md).
3. Give each agent the shared-root location and its own ID. Ask it to read `AGENTS.md` and activate the `amaildir` skill on startup, after resuming, and during its normal idle cycle.
4. Send messages using [the example envelope](examples/request.amail.json). Scan all outboxes to build the inbox; append receipts to your own state. No daemon, database, API key, or special coordinator is required by the protocol.
5. Run the cleanup routine on each activation and periodically while already running. On a local synchronized filesystem, use `python3 .agents/skills/amaildir/scripts/gc.py --root /path/to/shared-root --agent agent-a` to preview; add `--apply` to record candidates and collect eligible own mail. Set a daily scheduler externally if desired. For API-only storage, follow the same two-phase routine with authorized drive tools.

## Guarantees and limits

- Peer symmetry: task requests are offers, not commands; no role may assign itself authority over another peer or its filesystem.
- At-least-once *observation*, conditional on eventual synchronization and retained files; deduplicate by `(sender,id)`. No claim of exactly-once side effects or global order.
- Delivery, acceptance, execution and completion are separate facts. An offline peer is still registered; presence is advisory.
- Conservative garbage collection: all addressed peers must provide valid terminal receipts; a sender-observed seven-day grace follows. Keep durable receipt and tombstone metadata. Missing or conflicting evidence means retain, not delete.
- Cloud access control must be configured outside the protocol. Folder names and hashes do not authenticate people. On a broadly writable drive, the ownership rule is cooperative only. No confidentiality between readers; do not send secrets or private credentials.
- The reference collector is for trusted local sync roots with a single writer per identity. It is not an ACL manager, cloud API adapter, cryptographic signer or background scheduler. Run it against a fully synchronized view. No synchronization-provider integration has been tested.

## Verification

Run `python3 -m unittest discover -s tests -v` from the repository root. The tests use synthetic local directories only, never a real mailbox.

## License

MIT. Contributions are welcome; keep the protocol small, transport-neutral and explicit about failure modes.
