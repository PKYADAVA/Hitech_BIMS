# Feed requirement engine

Code: `broiler/services/feed_requirement.py` (pure arithmetic), gathered and served by
`daily_entry_lookup_payload` in `broiler/views.py`. Web panel and phone both read the same payload.

## Before (audit)
- REQUIRED = phase cap x live birds + what departed birds *actually ate* (flock average at the day they left).
  It moved with consumption, so over- or under-feeding changed the "requirement".
- SENT = farm receipts (farm level; deliveries are booked to a farm, not a batch). FED = batch daily entries.
  BALANCE = farm receipts less all flocks' feeding. These were already right and are unchanged.
- No TO FEED floor (negative shown as "over cap"), no suggested dispatch.
- Feed Check / typed-row adjustment used cap minus fed-so-far as what a lost bird gives back.

## After
- REQUIRED = placed x cap - sum(birds x future entitlement). Future entitlement = share of the phase cap on days
  strictly after the day the bird left, weighted by the Standard's daily feed intake (even spread if the breed
  has no standard rows). Per phase, per departure group. Deaths, culls, sales and unbilled lifting each counted once.
- TO FEED = max(0, REQUIRED - FED). Suggested dispatch = max(0, TO FEED - BALANCE); a calculation only.
- Payload adds per row: to_feed_kg, suggested_dispatch_kg, future_per_bird_kg, requirement_unresolved;
  top level: feed_plan_totals (from unrounded rows), feed_adjustment_ledger (age, item, birds, per-bird, kg).
- Corrections need no reversal logic: the figure is recomputed from the records each time, so a corrected
  mortality replaces its old effect.
- Suggested Dispatch is worked out for the whole farm (every active batch's To Feed less the farm's stock) and each
  batch is shown its share pro rata to its own To Feed, so sibling batches never each subtract the same stock.
  One batch on a farm: simply max(0, To Feed - Balance). Sent, Fed and Balance are unchanged.
  A sister batch's feed saved on the entry day counts on both sides (out of the stock, off its own need); before
  24-12-2026 it counted only against the stock, which overstated the farm's dispatch by that day's kilos.
- One rule, three copies: `row_position` (server), `feedRowPosition` (phone), `feedRowPosition` (web panel),
  all held to `mobile/src/domain/feedSummaryVectors.json` (Jest, `broiler/test_feed_row_rule.py`). With nothing typed
  the clients show the server's own `to_feed_kg` / `suggested_dispatch_kg`.

## Known limits
- Open-ended last phase with no breed standard and a bird leaving inside it: left unadjusted, flagged
  `requirement_unresolved`.
- A hole in the daily standard inside a phase: that phase is left unadjusted for deaths inside it and flagged
  (`requirement_basis: unresolved`, `standard_gap_ages`, a `standard_gap` issue). A breed with no standard rows at all
  is labelled `even_spread`. Neither is silent.
- Age is measured from the first chick placement. If chicks were placed on several dates the batch is flagged
  (`late_placement` issue); entitlement is not re-aged per placement.
- **Zero adjustments, and no ledger rows, can be correct.** A departing bird only has entitlement to give back for days
  *after* it leaves, inside a phase that has a cap. When the bird leaves after the last capped phase there is nothing
  to give back, so no row is written and reconciliation agrees. Example from production (checked 25-12-2026): Batch 51
  (BAH-1209-1) has seven Bird Sales, all at age 38 or later, and the Feed Phase Master's phases are 1-12, 13-26, 27-36 and
  37+ with a cap of 0.000 on the last; every phase is already over for those birds, so the batch has no ledger rows.
  Fifteen open batches are in this state, ten more have no departures yet, and three are empty; none is a fault.
- **A flock whose birds have left but whose placement date is unknown cannot be aged**, so it also gets no rows. That is
  not expected behaviour: reconciliation opens a `missing_placement` issue for an open batch that has departures
  (sales, deaths, culls, posted lifting) and neither a Start Date nor a chick transfer into the batch. The issue names the
  batch, counts the departures and says to set the Start Date or record the placement transfer. Nothing is guessed,
  changed or written to the ledger; the issue closes by itself on the first check after the date exists.
- An item on several phase lines sums the lines (the old code used the largest cap for display only).
- A flock with no live birds shows To Feed 0 and Suggested Dispatch 0 (the shortfall is history, not a dispatch).

## Adjustment ledger (migration 0095)
Table `broiler_feedrequirementledger`, append-only (model and queryset refuse update/delete). Written only by
`broiler/services/feed_ledger.sync_batch`, triggered by saves/deletes of Daily Entry, Bird Sale and Lifting Challan
(`feed_ledger_signals.py`) and by `manage.py sync_feed_ledger` (backfill, bulk edits). One row per source
transaction (mortality, cull, sale, lifting) x feed x phase, holding original / historical / future entitlement per
bird, adjustment kg, calc version, standard version (hash of the daily standard + phase lines), user, reason, time.
A change appends a reversal (negative kg, `reverses` -> old row, one-to-one so it cannot be reversed twice) and a
replacement with the next revision. Unchanged input writes nothing. The batch row is locked during a sync; a unique
constraint is the backstop. `adjustments_as_of(batch, moment)` replays the ledger at any past moment.
The existing `alerts.AuditLog` was inspected first: it records who edited a source record, but holds no calculation
snapshot, so it could not answer "what did the engine say then, from which standard". The ledger is excluded from the
alert stream to avoid duplicating itself there. Standard Master, Feed Phase Master and transaction tables are unchanged.

## Decision: the ledger is an audit shadow, not the source of truth
Operational records (Daily Entry, Bird Sale, Lifting Challan, stock transfers) stay authoritative. The Feed Summary
is computed from them; the ledger records what that computation said and why. Making the ledger authoritative would
need its own migration design and approval. To keep the shadow honest:

* **Sync on commit** (`feed_ledger_signals.py`): a record's save schedules one sync per affected batch after the
  transaction commits, so a Bird Sale and the challan it takes over are seen together and the same birds are never
  briefly adjusted twice, a rollback writes nothing, and a ledger fault cannot affect the save. A record moved to
  another batch syncs both. `LiftingChallan.recompute_totals` (queryset `update()`, no signal) schedules a sync itself.
* **Failures are visible**: a failed sync is logged and raises a `FeedLedgerIssue` (`sync_failed`), counted on repeat,
  shown in the admin and announced by the alerts stream; the next successful sync closes it.
* **Reconciliation** (`services/feed_ledger_reconcile.py`, `manage.py reconcile_feed_ledger [--fix] [--retry]`):
  re-derives the adjustments from the records through the engine and compares them with the ledger (totals and the
  fingerprints of the active rows). Differences raise a `mismatch` issue; `--fix` re-syncs (append-only); `--retry`
  re-attempts failed syncs. Exit status 1 while anything differs (`missing_placement`, `late_placement` and
  `standard_gap` are diagnostics, not differences). **Scheduled nightly (detect only)**: the
  GitHub workflow `reconcile-feed-ledger.yml` (02:40 IST) POSTs to `/tasks/reconcile-feed-ledger/` with the same
  `X-Alert-Scan-Token` as the alert scan (404 on a bad or missing token, POST only). That endpoint never fixes or
  retries: it opens an issue (one alert, then only a sighting count while it stays open) and closes it once the
  records agree again. It answers counts and batch numbers only, 500 if some batch could not be checked, 409 if a run
  is already in progress. `--fix` stays a person's command.
* **Master date**: the ledger, the reconciliation and the lookup all read the Feed Phase Master through
  `phase_lines_for(batch, date)`. The ledger uses the master in force today (`master_date`), the lookup the master in
  force on the entry date; they are the same for today's entries. A program replaced since the last sync shows up as
  drift in reconciliation and is re-synced under a new `standard_version`.
* **Replay clocks** (`adjustments_as_of(batch, moment, through_date)`): `moment` is ledger time (what the ledger said
  then); `through_date` is transaction time (departures dated before that day, as the lookup does for an entry on that
  day). They combine. The lookup's own history is not replayed from the ledger.
* **Database protection** (migration 0097, PostgreSQL): a trigger refuses UPDATE and DELETE on the ledger table;
  check constraints (0096) tie the sign of `adjustment_kg` to the entry kind and forbid negative entitlements. Users
  who wrote ledger rows can no longer be deleted (deactivate them).
* **Reasons and attribution**: the user comes from the request context (checked with a real bearer token). The reason
  is, in order: an explicit one passed to the sync, `alerts.context.add_extra_meta(reason=...)`, an `X-Change-Reason`
  header or a `reason`/`change_reason`/`edit_reason`/`correction_reason` form field, then an automatic
  "Daily Entry edited" style note. When a reviewer approves a **change request**, the requester's own note is set as the
  reason ("Change request #N: <note>", or "Change request #N approved" if there is none) for that approval only, so the
  reversal and replacement rows carry it. Direct edits keep the automatic note; the Daily Entry edit screens still have
  no reason field.
