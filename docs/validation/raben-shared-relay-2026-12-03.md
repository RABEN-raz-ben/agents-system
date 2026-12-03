# RABEN shared Relay acceptance · 2026-12-03

Tested clean implementation: `2854499dcf2641d55b03739314f6f5b0ea0ff936`. Parent: `8c54d91`, the distributed Relay checkpoint. Codex authored the change. PostgreSQL 17.12 ran in disposable directories on Darwin arm64 with Python 3.12.12. All tested credentials, projects, notes and runs were synthetic.

| Evidence | Observation |
| --- | --- |
| Focused acceptance | 52 passed in 35.3 s on the clean commit. Temporary PostgreSQL exercised invitations, lost-response replay, separate credentials, project grants, publication, revocation, v1-to-v2 migration, encrypted restore, and shared work. |
| Two complete companions | Two independent Uvicorn Relay installations each used their own SQLite, local admin identity, paired member and supervised worker. Both connected to one separate coordinator and one PostgreSQL. Their workers entered distinct scripted model transports concurrently. |
| Privacy and authorization | A private SQLite note was absent from the other installation and central data, and explicit export was rejected. Foreign project reads and writes, cancel by the wrong member, self-verification, and a reused invite from a different device were denied. A submitted evaluation became visible only after approval of its exact digest. |
| Database outage | Both companions stayed up with local SQLite while the same coordinator origin restarted against an unreachable database. New shared tasks were rejected. Two offline staging attempts yielded one receipt, and after reconnection exactly one record was published. |
| PostgreSQL TLS and portability | An actual disposable TLS server accepted the matching hostname and rejected the other name with the same trusted certificate. Read-only probing left an empty namespace untouched. Upgrade preserved existing queued work and produced a stable identity. Signed encrypted restore preserved data and the identity while invalidating restored member keys, invitations and old leases. |
| Chrome | A real PostgreSQL-backed coordinator verified invitation issuance, masked reveal, worker controls and Hebrew RTL. The separate companion browser flow used an explicitly labeled local-proxy fixture to test join, retry, offline staging and Hebrew RTL. The three-process integration exercised the live companion path. |
| Existing offline lanes | 985 discovered, 939 passed, 22 skipped, 11 failures and 13 errors. The failing/error test IDs are identical to the previous distributed checkpoint's Mac baseline. |

No connection to Render, production credentials, production migration, deployment, or inference through an external provider was used. The two-instance path exercised scripted model transports. Existing isolated Laboratory mechanisms and the earlier real local-model checkpoint retain their separate evidence. The hosted workflow configuration includes these tests when the branch is published through an authorized process.

[Coordinator secrets, one-time enrollment and production activation steps](../RABEN_SHARED_RELAY.md)
