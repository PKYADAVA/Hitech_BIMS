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

## Known limits
- Open-ended last phase with no breed standard and a bird leaving inside it: left unadjusted, flagged
  `requirement_unresolved`.
- An item on several phase lines sums the lines (the old code used the largest cap for display only).
- A flock with no live birds shows To Feed 0 and Suggested Dispatch 0 (the shortfall is history, not a dispatch).

## Adjustment ledger (migration 0092)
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
