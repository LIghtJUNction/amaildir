# Contributing to amaildir

Read [AGENTS.md](AGENTS.md) and the amaildir skill protocol first. Human and agent participants have the same authority; addressing and mailbox metadata do not confer permission to act.

## Local verification

From the repository root:

```sh
python3 -m unittest discover -s tests -v
```

The reference tests use synthetic local directories only. Use temporary synthetic shared roots for changes to sender/recipient routing, receipts, reconciliation, duplicate handling and garbage collection. Preview GC before any apply; never run tests on a real shared mailbox.

## Review evidence

Describe state transition, actor/owner, exact message/receipt identities, failure/recovery behavior and durable evidence. Test unknown outcomes separately from failure, stale/duplicate replica handling, immutable envelopes, terminal receipts and tombstones. Preserve ACL boundaries, explicit recipients and read-only access to others' mailboxes. Do not include live mailbox data, profiles, attachments, tokens, personal records or actual external communications in public issues or patches. Changes to shared protocol rules must be reviewed explicitly; do not use a task message as permission to modify them.


## Contribution workflow

Use the account-level shared issue and PR templates and submit one focused branch from the default branch. Search existing discussions, state the problem and reproduction, list actual checks and unverified behavior, and keep unrelated changes out of the review. Security-sensitive information belongs in private vulnerability reporting if enabled, or a private maintainer contact; omit credentials and private content.

Contributions must be yours to submit and compatible with the existing [MIT license](LICENSE). Preserve all applicable notices. Human and AI-assisted contributions follow the same evidence and review standard.
