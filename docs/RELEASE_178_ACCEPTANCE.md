# SERVER release #178 — 2026-12-19

**Verified for service operation and scheduled collection.** This record covers
[the change from #170 to #178](https://github.com/AlexBomber12/megaraid-dashboard/compare/059d2f3...0b1cb35).
All times are UTC. [Current state](CURRENT_STATE.md) lists the deployment profile.

| Role | Commit | Schema |
| --- | --- | --- |
| Previous deployment / application rollback target | `059d2f3e510553ac0e59e58f414749b9d41fca91` | `0010_event_outcome` |
| Installed [#178](https://github.com/AlexBomber12/megaraid-dashboard/pull/178) | `0b1cb351b82de0332364c62f0e4eaa2754f7a40e` | `0010_event_outcome` |

## Why this was a separate transition

The running process, release metadata and prior receipt identified #170. A direct
preflight query confirmed revision 0010 and the nullable `events.outcome` column.
The November #155 / 0009 checkpoint was historical. Existing NULL outcomes are valid.
Both releases share the same ten revisions. The SQLite transaction handling in
`migrations/env.py` changed in #172, including acquisition of the writer lock with
`BEGIN IMMEDIATE`. The standard [deployment tool](VERSIONED_DEPLOYMENT.md) refused
the pair in rehearsal. The dedicated, separately reviewed kit pinned both migration
trees, including installed package files. No schema conversion or downgrade was needed.
Keep the standard guard for future deployments.

## Production evidence

- [Main CI run 690](https://github.com/AlexBomber12/megaraid-dashboard/actions/runs/50389342684)
  passed. The application source archive SHA-256 matched the deployed release metadata
  (`75afa70ca7ec06a26931760e3de51be903de2bb2ef28d0aaec286c2daf2ecdaf`).
- At 00:28 the operator used SQLite online backup with live WAL, copied configuration
  and checked file hashes, owners and modes. The standalone DB and a temporary restore
  passed integrity and foreign-key checks. Counts and snapshot boundaries matched
  the source transaction. The restored file initially matched the backup byte for byte.
  The live service kept its PID. This was a file-level restore without an application start.
- The worker created a second private deployment backup. The service started from
  #178 at 00:36:09. While the receipt read `active_waiting_for_collector`,
  `/healthz` already returned OK and the last-run metric was zero. Wait for a
  successful cycle before accepting a new process.
- The durable receipt reached `verified` at **00:41:17 UTC (01:41:17 CET)** with
  a newly persisted snapshot, preserved settings, legacy configuration and policy,
  and no controller writes by the deployment. The worker checked the schema and
  collection evidence. The second successful Collector timestamp advanced by
  300 seconds at 00:46 on the same PID. Both cycles took about 3.61 seconds.
  Metrics reported optimal grades for the controller, eight PDs and one VD.
  Local HTTPS with the public hostname verified the certificate and returned 401
  without credentials. The pinned StorCLI and base unit hashes were unchanged.

## Recovery evidence and limits

Two separate offline Ubuntu 24.04.5 VM disks exercised systemd, sudo and simulated
StorCLI with synthetic SQLite history, a 30-second interval and no external delivery.
One exercised explicit rollback. A separate reviewer injected a failure after the
new process saved a snapshot and a test event. Automatic application rollback to
#170 retained both. The tests compared historical rows, including NULL outcomes,
and confirmed a committed WAL marker in the backup.

Both rehearsals rejected a corrupted backup. After application rollback they
quarantined damaged database files, restored a byte-identical copy under a startup
guard and resumed collection on #170 after explicit release. The later test event
was lost as expected. **Application rollback keeps the live database. Restoring
a backup loses subsequent history**, including audit and delivery markers.
Use the private #178 kit and matching receipt for any authorized recovery.
Keep the independent preflight copy distinct from the worker's recovery context.
Never restore just because SSH disconnected. See [status checks](CURRENT_STATE.md#recovery-after-ssh-disconnect-or-repeated-activation).

No production rollback, full post-switch row comparison, independent protected
journal review, authenticated browser walkthrough or new notification delivery
test was performed. The lab used local HTTP and a restricted controller profile.
Recurring off-host restores and independent outage / staleness detection remain
[open](MAINTENANCE_HANDOFF.md). Deployment evidence does not exercise every
failure scenario addressed by #171–178.
