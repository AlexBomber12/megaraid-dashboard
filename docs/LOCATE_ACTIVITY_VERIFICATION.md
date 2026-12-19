# Locate activity: supervised hardware acceptance

## Initial production defect and subsequent verification

On 2026-11-01 the owner reported that Locate Start was accepted by the controller
but no visible LED changed. This is a failed physical acceptance check, even though
the UI already labels LED state unverified. Do not mark Locate operational or the
whole product hardware-verified from a successful command or passing fake tests.

The supervised change completed verified on 2026-11-01 at 17:52:02 UTC: Off -> On,
audit ID 1, with array state and other settings preserved. Live buzzer Enable
preflight also passed without any buzzer write. On 2026-11-05 the owner confirmed
that physical Locate identification works. On 2026-11-06 the owner confirmed all
eight cage LEDs checked. This owner observation is separate
from command acceptance; it does not certify unrelated hardware actions.

## Physical cage labels

The owner defines S0-S7 as physical front-facing cage positions in one horizontal
row, left to right. Controller addresses are preserved:

| Physical cage | Controller address |
| --- | --- |
| S0 | 252:4 |
| S1 | 252:5 |
| S2 | 252:6 |
| S3 | 252:7 |
| S4 | 252:0 |
| S5 | 252:1 |
| S6 | 252:2 |
| S7 | 252:3 |

Display labels and the single-row front view use this mapping. Narrow viewports
scroll the diagram horizontally instead of wrapping cages into additional rows.
URLs, action targets,
stored controller slot IDs, serial identity and command approvals continue to
use controller addresses. Missing drives must leave their physical positions
empty instead of shifting neighboring cages. Previous/Next follows physical order.

The owner describes eight SATA drives in cages, connected through two four-way
breakout cables. Blue LEDs remain on and green LEDs indicate activity. This does
not establish SGPIO/SES wiring or remotely controllable identification LEDs.

One identity-verified, read-only controller inspection reported:

| Property | Observed value |
| --- | --- |
| Auto detect BackPlane | SGPIO/i2c SEP |
| Use drive activity for locate | Off |
| Enable LED Header | No |
| LED Show Drive Activity | Yes |
| Dirty LED Shows Drive Activity | No |

The owner authorized enabling only `activityforlocate`. The pinned installed
StorCLI 1.23.02 global help explicitly lists `set activityforlocate=<on|off>`.
[Broadcom's reference](https://docs.broadcom.com/doc/12352476) describes this mode
for identifying drives through activity where SGPIO/SES is unavailable. That
documents the setting, not compatibility of the installed cages. Do not infer
that enabling LED Header or changing backplane detection is necessary.

## Reviewed one-property operation

`scripts/locate_activity.py` is a root operator tool, separate from application
startup and HTTP routes. Use a root-controlled copy of the reviewed source and
its imports, verified against the reviewed archive hash before execution.
Running a mutable user-owned staging script as root is not this procedure.

The CLI actions are `prepare`, `plan`, `apply`, `status` and `restore`:

1. `prepare` validates the running #141 service profile, pinned binary, protected
   help hash and existing controller identity policy. It creates an isolated,
   root-only approval containing just the property On/Off commands. It does not
   extend the application's 79-command policy or sudoers permissions.
2. `plan` reads identity, the explicit property and the eight-member optimal array.
   It does not write. Missing, malformed or changed evidence refuses execution.
3. The owner opens a time-limited maintenance window in the existing UI.
4. `apply` requires that persisted window twice, including immediately before
   dispatch. It commits audit intent first, sends only Off -> On, and reads back
   the result. A fingerprint checks that array membership/state and other
   Policies/Defaults stayed unchanged. SQL audit access uses the service identity
   so it does not leave root-owned SQLite sidecar files.
5. Inspect `/var/lib/megaraid-dashboard-led-maintenance/status.json`. The protected
   receipt and per-attempt history live under its `private` directory. A timeout,
   lost response, verification failure or incomplete audit must not become success
   or trigger an automatic retry. `status` reads without rewriting that history.
6. `restore` can undo a matching, verified Off -> On change during maintenance;
   it cannot blindly disable an unmanaged setting. No automatic rollback writes.
   Each restoration attempt retains the original verified-change receipt. If
   preflight proves that restoration was not sent, reopening maintenance permits
   an explicit retry. An uncertain dispatched restoration still requires inspection.

This tool never starts/stops Locate, Patrol, CC or rebuild, changes array
membership, restarts the application, changes schedules/clocks or migrates the DB.
The supervised property change used the #141 baseline on 2026-11-01. Application
release #146 was separately authorized and installed verified on 2026-11-06. Do not
rerun this historical baseline-specific property procedure on a newer release.

## Physical acceptance procedure and completed owner check

The owner confirmed all eight cage LEDs checked on 2026-11-06. The following is the
procedure used to distinguish physical observation from command acceptance; it does
not request a repeat test. After a separately authorized change finishes verified:

1. Send Locate Stop to clear the previously accepted Start.
2. Send Locate Start and have the owner identify the visible LED change on that
   exact cage. Record the slot and observed pattern privately.
3. Send Locate Stop and have the owner confirm the identification pattern ends.
4. Check persisted action audit, the next normal Collector sample and application
   health. Do not force array operations to make the blink pattern easier to see.

If there is no visible effect, Locate remains unsupported/unverified for this
wiring. Do not experiment with unrelated controller flags or disk faults. Report
the limitation and review the cage/backplane/cable specifications before any
further hardware configuration. A command response cannot replace observation.

## Readiness boundaries

| Scenario | Software evidence | Real SERVER evidence / remaining acceptance |
| --- | --- | --- |
| Views, charts, Observed and normal Collector refresh | Browser/API regressions | #155 managed activation, drawn charts/ranges, filtered Events polling and automatic/manual Observed passed on 2026-11-08; older #153 multi-sample/range/sort checks remain dated; see CURRENT_STATE.md |
| Telegram transport | Delivery contract and fake incidents | One neutral test received by owner; no fault induced |
| Buzzer Disable -> sample `Disable` -> Enable | Full fake UI/API/wrapper/SQL round trip shipped in #146; retained through #155 | Real Disable -> On -> Disable and success/observed-change events confirmed by normal samples on 2026-11-06; initial Disabled restored after the test; later owner-selected Enabled confirmed by the 2026-11-06 18:13 UTC normal sample, maintenance closed; Silence/acoustic effect unverified |
| Locate Start -> visible identification -> Stop | Exact commands, identity and persisted audits checked in software | Activity mode verified On; owner confirmed all eight LEDs on 2026-11-06 |
| Patrol and CC status/schedules | Saved/live response parsing and browser scenarios | Natural operation observed; no start/stop drill on healthy array |
| Maintenance, expiry and refusals | Persisted-window and late-revocation tests | Required for the approved one-property operation |
| Replacement, UGood, spin down, spare and foreign operations | Fake-hardware success/refusal/recovery scenarios | No destructive physical drill; not hardware-certified |
| Versioned install and rollback | Isolated filesystem, permissions and failure tests | Historical #141 adopted; [managed #178 verified](RELEASE_178_ACCEPTANCE.md); real rollback not drilled |

These are separate acceptance boundaries. Keep unresolved physical behavior visible
in release notes and handoff; do not describe the dashboard as all buttons fully
working on this hardware.
