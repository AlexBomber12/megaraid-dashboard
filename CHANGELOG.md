# Changelog

## Production checkpoint — 2026-12-19 (#170 → #178)

- [SERVER #178](docs/RELEASE_178_ACCEPTANCE.md) retained schema 0010 and the existing
  controller policy. Two scheduled collection cycles succeeded.
- #171–173 address SMART and drive identity conflicts, SQLite revision changes and
  daily retention, future samples and partial live updates.
- #174–176 cover Locate receipts, cancellation, logging, maintenance failures and
  restricted fresh installs. Existing SERVER retained its service account.
- #177 records the audit and verification rules. #178 bounds subprocess cleanup
  when descendants inherit StorCLI output pipes.

## Previously shipped by #170

- Added critical firmware log alerts, a persistent per-controller cursor and shared read caching.

- Unified event levels, explicit recoveries and firmware severity filtering. SERVER already used schema 0010 before #178.


## Production checkpoint — 2026-11-08 (#154-155)

Installed `8da1a9369342212767c49af190e2e513aae988d7` (#155), from #153 / `211dfb2`,
including #154 / `970d16b`. Fresh current-head review without findings and all three
green CI jobs preceded activation. Managed verification: 14:04:55 UTC (15:04:55
Europe/Rome); normal Collector, preserved settings/policy/configuration and healthy
1 controller / 8 PD / 1 VD. Documentation follow-up saw two normal completions and
no new process warning/error events or traceback.

- #154 simplifies duplicate health/technical/action rows and Events labels/counts.
  Bare per-tile error badges and duplicate sparkline are removed; fault reasons,
  table/detail counters and Error Counter History remain. Command gates unchanged.
- #155 independently updates global category navigation for excluded arrivals while
  preserving filtered cursors/queries and quiet DOM nodes. Measured threshold text
  stays spaced inside the plot at both edges. Isolated browser regressions cover
  category/severity/combined/empty cases and close thresholds at 1440/390 px.
- #155 checks: 3430 default (one existing skip), 100% statement/branch coverage,
  515 safety and 315 Chromium; 60 focused checks. #154: 3411/515/305 respectively.
- Production graphs/ranges, Events filters/quiet poll and automatic Drive Observed
  13:55:10 -> 14:04:50 UTC passed; manual refresh read the same latest saved sample.
  No production event injection, threshold change, forced poll or controller write.
- Docs #147 and knowledge-vault #4 were merged on 2026-11-08. Independent monitoring
  and recurring/off-host backup plus separate-copy restore remain unverified transfer
  gates, or need explicit owner-accepted deferral. [Acceptance](docs/RELEASE_155_ACCEPTANCE.md).

The following release checkpoints retain their original dated evidence and pending
items; current status is above and in [CURRENT_STATE](docs/CURRENT_STATE.md).

## Production checkpoint — 2026-11-08 (#151-153)

Installed `211dfb269b6e662da57e6432a59212a328071904` (#153), from `76ebf1f` (#152),
after fresh current-head +1 and all three green CI jobs. Managed verification finished
at 11:20:15 UTC (12:20:15 Europe/Rome). Post-install acceptance checked two normal
Collector polls, healthy 1 controller / 8 PD / 1 VD, preserved settings/policy/config,
and no new process warning/error or traceback. RAID was not changed.

- #151 fixes A1 fault-signal colours, A2 fault-row overflow, A3 shared initial/range
  chart structure/data, A4 local 24-hour time and A5 consistent Celsius text.
- #152 shares health summaries, Unknown counts/neutral modes, normal-temperature
  presentation, tokens/chart theme and scoped CSS cleanup. Its service installation
  verified, but UI acceptance found intermittent blank swapped canvases and stale
  Drive Observed; those findings were not accepted as ready.
- #153 keeps controls outside the swap target, initializes charts after HTMX settles
  and refreshes Drive Observed with guarded health regions. Four new tests fail on
  the old code and pass with the fix, inspecting real paint without repair redraws.
- Production 7d/365d/30d swaps keep both charts; Observed advances automatically
  11:10:28 -> 11:20:10 UTC and manually 11:20:10 -> 11:25:10 UTC. Selected range,
  S0-S7 mapping, both Drives sort directions, 8 Healthy and Buzzer Enabled remain.
- Release checks: #151 3412/515/299; #152 3416/515/301; #153 3416/515/305
  default/safety/Chromium tests, one existing default skip and 100% statement/branch
  coverage each. All three CI jobs and fresh review passed for each PR.
- No dependency, DB schema, auth/CSRF, StorCLI command contract/policy, controller
  setting or Telegram transport change. Historical events and delivery state retained.
- Independent monitoring and scheduled/off-host backup with separate-copy restore
  remain unverified handoff gates; docs PR #147 and vault #4 still need merge/acceptance.
  TB/TiB semantic conversion and broad cosmetic renaming remain optional follow-ups.

## Production checkpoint — 2026-11-07 (#150)

Installed `f9e736fab4f9b78718d7db9e0774ef0f41ed8f38`, from #149 / `9f2693e`, after
fresh current-head review without findings and all green CI. Managed verification
finished at 22:38:55 UTC (23:38:55 Europe/Rome) after a new normal Collector sample.
Application/database/Collector, settings/policy/configuration, fresh 1/8/1 exporter
grades, all eight cards, mapping/sort and both Observed refresh paths passed.

- Use Healthy / Attention / Critical / Unknown consistently across health views.
- Retain 8 Healthy, fault counters and numerical error badges; two additional
  disposable-DB badge/recovery checks passed. Keep raw controller codes in details.
- #150 CI: 3411 default tests (one existing skip), 100% statement/branch coverage,
  515 isolated safety and 292 Chromium cases. No controller write or production fault.
- Read-only follow-up on 2026-11-08 confirmed the current healthy release, fresh
  metrics and normal collection. Documentation/vault publication is authorized;
  independent monitoring and recurring backup/restore proof remain open.

The following #149/#146 checkpoints retain their original release-specific evidence.

## Production checkpoint — 2026-11-07 (#149)

Installed `9f2693eb3000cc908cb1393f127fe98730ec8abc` from #148 / `510ce9b` after
fresh current-head +1 and all green CI. Managed verification finished at 16:55:45 UTC
with preserved settings/policy/configuration and a newer normal Collector sample.
UI checks covered Overview, Drives, all eight detail pages, mapping/sort and both
Observed refresh paths. Buzzer remains Enabled. Loopback exporter 8092 reports
healthy 1 controller / 8 PD / 1 VD. No controller writes or induced fault.

- #148 shares drive-health assessment across tiles, list, detail and position diagram.
- #149 corrects new UBad/initial confirmed CV-absence incidents, shared CV/configured
  temperature/empty-inventory grades, healthy spares, PD/VD metrics and the
  Partially-Degraded alias; shows live monitoring uncertainty without inventing faults.
- 3404 default tests (one existing skip), 100% statement/branch coverage, 515 isolated
  safety cases and 291 Chromium cases; 51 saved-data incident chains with mocked delivery.
- Raw firmware vocabulary is still visible in #149. The requested common health
  vocabulary is a separate follow-up, not part of this deployed checkpoint.

The #146 checkpoint below is historical; its physical LED and supervised buzzer-setting
evidence remains valid within those separate acceptance boundaries.

## Production checkpoint — 2026-11-06 (#146)

Installed `8b60b7242c0b908ff4fc86a8f07a8aa983288109` after fresh +1 and all green CI.
Managed activation reached verified with a newer normal Collector sample and preserved
settings/policy/configuration. Production UI verified all cage labels, eight detail pages,
physical navigation and Drives sort/refresh. Owner confirmed all eight physical Locate LEDs.
Real Buzzer Disable -> On -> Disable setting/audit acceptance passed with normal samples;
initial Disabled restored after the test. The later owner-selected Enabled setting
was confirmed by the 2026-11-06 18:13 UTC normal sample, maintenance closed; no extra
follow-up write needed. Silence/acoustic alarm and real rollback unverified.

### Delivered through #146

- Label SERVER cages in one horizontal row S0-S7: S0-S3 map to 252:4-7,
  S4-S7 map to 252:0-3. Show controller addresses alongside labels;
  retain real addresses for all commands and leave gaps for missing drives.
- Sort the Drives list by physical S number by default and on Slot header clicks;
  preserve the chosen direction through live refresh and retain real-address links.

- Add an explicit, audited root-only Locate activity configuration procedure with
  pinned help/binary, UI maintenance, readback and preserved array/settings checks;
  all eight physical Locate LEDs are now owner-confirmed; application grants stay unchanged.
- Correct release readiness records after physical Locate failure; distinguish
  fake software tests, observed controller state and physical acceptance.

- Share buzzer Alarm aliases between UI and live prewrite checks so firmware `Disable`
  permits Enable; distinguish proven no-write refusals from uncertain command results.
- Describe buzzer audit entries as requests followed by outcomes, so rejected or
  failed commands do not claim that the buzzer setting was changed.
- Fingerprint nested root-controlled rollout evidence directories during adoption and
  preservation checks; refuse nested drift/links without changing configuration.
- Add a hash-pinned offline release tool, detached systemd worker, durable receipts,
  explicit already-installed handling and guarded application rollback preserving live DB history.
- Reject migration/profile changes; retain protected settings/policy checks and normal-collection acceptance.
- Reconcile source/Obsidian documentation and event-driven maintenance handoff; no new automation.

## Production checkpoint — 2026-11-01

Historical installed application: `27af3da` (#141), including #139 readable times/control simplification,
#140 compact scheduling/observed state and #141 Reported schedule/live Observed header.
Fresh review and CI passed before activation. Production GET checks exercised manual and
automatic refresh using normal samples; settings/grants preserved and no controller writes.
This historical checkpoint was superseded by the managed #146 activation on 2026-11-06.

## Delivered in #139 - Readable chart times and observed mode labels

- Show short browser-local dates/times on RoC, drive-temperature and error charts;
  full date/time and timezone remain in hover. Limit horizontal labels to eight
  and retain times for sparse history. Parse legacy UTC bucket labels explicitly as UTC.
- Remove known CC/Patrol mode prose repeated by selected buttons, preserving
  reported intervals and unknown/disabled modes. Selection remains based on saved state.
- Hide the CC Concurrent/Sequential switch for exactly one saved VD, retaining CC
  Start/Stop and Patrol modes. Remove unsupported Mark Bad from rendered drive rows;
  retain existing API/wrapper refusal and safety gates.
- Add an operator action reference. No controller, authorization or schema changes;
  this follow-up shipped after the historical `cfad744` checkpoint below.

## Production checkpoint — 2026-10-31

Historical deployment record, not a semver tag: SERVER ran `cfad744` at this checkpoint.
See [current state](docs/CURRENT_STATE.md) for evidence and outstanding operational work.

### Delivered

- #134 (`25c2b74`): independent operator-chain safety fixes and refusal paths.
- #135 (`16c06d9`): compact Actions layout with the existing safety gates.
- #136 (`8b166c6`): identity-bound observed DG/Span/Row, shared Collector footer ages,
  and Patrol Auto/Manual/Unknown scheduling display without invented intervals.
- #137 (`cfad744`): bounded UTC recovery of a malformed legacy CacheVault learn date
  from its documented numeric counter; no schema, firmware, schedule or policy change.
- Neutral Telegram test accepted on 2026-10-30 22:11:08 UTC and receipt confirmed.
  No real hardware fault was induced or controller write used for validation.

### Documentation

- Reconciled current deployment, remaining monitoring/backup/tooling work, historical
  audit boundaries and Obsidian handoff. Future releases require review and green CI.

The older “Unreleased” sections below retain development history and original
intermediate behavior. They are not a list of changes missing from SERVER; current
Telegram text is concise plain text, with no inline button or runbook link.

## [Unreleased] - Compact Actions panel

### Changed

- Put controller, drive and foreign-configuration writes in a shared compact Actions
  panel, with one maintenance gate and reasons next to the affected action.
- Keep Locate Stop recovery available outside maintenance; preserve exact-command policy,
  CSRF, serial confirmations, foreign digests and dry-run defaults.
- Refresh the maintenance gate together with action availability after window expiry.
- Stack action rows on narrow screens, leave unknown modes unselected, and show automatic
  rebuild as status without unsupported controls. A silenced buzzer remains enabled.
- Clarify that hardware warning/critical Telegram alerts remain active during maintenance.

## [Unreleased] - Telegram alerts

### Added

- Optional alert-only Telegram channel (`TELEGRAM_ENABLED`, default off) with Russian
  messages that explain the problem, risk and one action; the final contract has no links/buttons.
- `event_deliveries` table (migration `0009`) for independent per-channel delivery and
  retry state; existing events are backfilled as already handled for Telegram.
- `python -m megaraid_dashboard.alerts telegram-test` for a neutral manual delivery check.
- `megaraid_telegram_alerts_total{result}` metric.
- A single critical `Monitoring stale` event after persistent collection failure
  (`COLLECTOR_STALE_ALERT_MINUTES`, at least 3 failed polls).

### Fixed

- Cap untrusted Telegram retry hints at 3600 seconds before per-event/global deadline
  arithmetic, safely handling overflow-sized integers and invalid values. Durably repair
  older excessive channel/attempted-retry deadlines without extending them on restart.

- Recognize controller-temperature recoveries missed by adjacent-sample event detection;
  persist two bounded recovery timestamps atomically with collection, including while
  Telegram is disabled. New episodes remain eligible after raw-history pruning, without
  adding recovery events or changing SMTP.

- Preserve recurring SMART and CacheVault replacement-required alerts by using their
  durable false-to-true transition metadata as an incident boundary; unchanged baseline
  observations still deduplicate, without adding SMTP recovery events.
- Preserve temperature-warning confirmation across repeated same-incident warnings.
- Bound Telegram response handling with a 10-second absolute deadline, 64 KiB byte cap
  and rejection of compressed bodies; keep 429 cooldown on unreadable responses.
- Release the scheduler write lock during Telegram network I/O so collection, retention
  and disk checks continue; revalidate later sends using current time/data/maintenance.
- Preserve physical-drive temperature warnings exactly at the hysteresis boundary;
  retain the controller detector's separate clearing rules for warnings and criticals.
- Filter Telegram eligibility before limiting the candidate batch, so accumulated
  nonthermal warnings cannot block critical alerts or due retries. Match the outage
  marker as a JSON boolean, excluding numeric/string lookalikes.
- Persist channel-wide Telegram HTTP 429 cooldown across cycles and restarts.
- Revalidate fresh data, original disk serial and current incident state before delivery;
  removed, replaced and recovered incidents never produce delayed warnings.
- Retain active critical alerts beyond three hours and eight failures, with bounded
  candidate batches, sends per cycle and capped retry backoff.
- Retry interrupted claims after validation; document possible duplicate delivery after
  ambiguous acceptance. Keep notifier health unhealthy while failed attempts await retry.
- Restrict monitoring-outage Telegram text to explicitly marked collector outage events.

### Changed

- Keep Russian Telegram alerts within two content lines plus a Rome-time/event-ID footer
  and 160 characters for SERVER / AI-SERVER. Distinguish failed, missing and offline
  disks; use only structured facts and retain detailed diagnostics in the event store.
- The intermediate inline runbook button was removed by the concise-message contract;
  final messages have no links, buttons or text parsing.
- Make `telegram-test` neutral and independent of incidents; manual success does not
  verify automatic delivery. Document existing detector limits without changing policy.

- A single failed collection is now a `warning` event instead of `critical`, so it no
  longer emails at `ALERT_SEVERITY_THRESHOLD=critical`.

## [Unreleased] - UI consistency fix pack

### Added

- Page-level live refresh (`live-refresh.js`): Overview, Controller, Drives, Drive detail and
  the Events/Audit status bar re-fetch every 30 seconds and swap `[data-live-region]` blocks.
  Refresh pauses while typing, while a dialog or replace-wizard step is open, and while the tab
  is hidden. The header shows `Live · HH:MM:SS`, `Paused` or `Update failed`, plus a manual
  refresh button.
- Accessible confirmation dialog (`confirm-dialog.js`) for drive advanced actions;
  destructive actions require typing the affected drive's serial number.
- Four-step progress stepper for the replace-drive wizard.
- `bytes_iec` template filter (`4000787030016` -> `3.64 TiB`).
- System status bar on the Drives, Events/Audit and Foreign Configuration pages.

### Changed

- Single v2 stylesheet: legacy v1 selectors removed; `:focus-visible`, type scale, shared
  `kv-grid`, `alert`, `disclosure` and `segmented` components, and 1024/760/720/560 px
  breakpoints. No page scrolls horizontally at 375 px.
- Maintenance start form moved from Overview to the Controller page (`#maintenance`).
- Foreign configuration import/clear live only on `/controller/foreign-config`; the Controller
  page shows status and a link. The foreign-config page does not auto-refresh because every
  load queries storcli.
- Title Case headings and buttons across all pages.
- Drives table sorts through header buttons with `aria-sort`; sort survives live refresh.
- Static asset version hashes every CSS and JS file, so browsers reload changed scripts.

### Fixed

- Replace wizard no longer hangs the tab when a step is cancelled (stepper mutation loop).
- Elements with the `hidden` attribute stay hidden regardless of component `display` rules.
- RoC temperature chart height stays bounded.

### Removed

- Header UTC clock (replaced by the live-refresh status).
- Unused `partials/alert_status.html`.

## Dashboard redesign

### Added

- New main page layout with one controller tile, eight-drive grid, recent activity timeline,
  and system status bar.
- Controller detail page at `/controller` with health, live operations, CacheVault, RAID
  configuration, hardware identity, buzzer controls, and RoC temperature history.
- Drive detail page redesign with backplane position diagram, inline error sparkline,
  fixed-height temperature chart, locate controls, and replacement entry.
- Buzzer control workflow: `Silence`, `Disable`, and `Enable` the physical controller alarm
  from the web UI.
- Advanced drive actions: Mark UBad, Mark UGood, Spin Down, and Make Hot Spare.
- Auto-refresh every 30 seconds for the main dashboard content.

### Fixed

- Drive detail temperature and error charts stay bounded instead of growing vertically.
- Activity feed shows the latest operator and system events in the redesigned main page.
- Controller alarm display distinguishes persistent buzzer configuration from an active
  physical alarm.

### Removed

- Legacy strip-of-tiles overview layout.
- Legacy overview partial path in favor of `/partials/main-page`.
