# Layer: cost posting, egg dispatch, and moving birds between flocks

All three, and the Journal rule in section 0, were built on 28-Nov-2026. How they behave now: LAYER_MODULE.md
sections 3c, 3l and 3m.

Design for three additions agreed on 28-Nov-2026. "Owner" lines are the owner's own choices. "Default" lines
are suggestions adopted so the work can proceed; any of them can be changed.

## 0. The Journal lists only its own entries (ERP-wide)

- **Owner:** only entries made from the Journal show in it; ledgers keep and maintain every transaction.
- Automatic postings (every module) are still stored as vouchers marked `system_generated`, so ledgers, trial
  balance, profit and loss and balance sheet are unchanged. The Journal screen, its cards, its phone list and the
  Journal Voucher Report leave them out.
- **Numbering (built after the rest):** what a module posts for itself is numbered in its own series, the type's
  prefix with `-A` (`JV-A/2026-27/0001`, `PV-A/...`), so typed numbers are not skipped. This includes Petty Expense,
  whose vouchers are automatic ones. Opening vouchers keep `OPV`. Existing numbers do not change, so earlier gaps
  stay, and typed numbers carry on after the highest already used in the typed series.
  Editing a posted petty expense replaces its voucher, and the new one keeps the old number, so an older one stays
  `PV/`. Only a date moved into another financial year gets a new `PV-A/` number.
- The Journal screen opens on all dates; its two "this month" cards narrow it to the month. It says so when there
  are more vouchers than one page of 500 holds.

## 1. Chick, feed and medicine cost in the accounts

- **Owner:** *expense as used*. Each posted chick receipt, feed consumption and vaccination / medicine entry
  goes to cost accounts when it is posted. Flock expenses already work this way. **Flock closure posts
  nothing** and never depends on accounting.
- **Default:** a switch and cutoff date of its own (`post_costs`, `costs_cutoff_date`), **off**. Sharing the
  sales switch would make feed entries start being refused, for want of accounts, on a site that already
  posts sales.
- Automatic entries (in the ledgers, not listed in the Journal):

| Document | Debit | Credit |
|---|---|---|
| Chick receipt | chick cost account | chosen chick credit account, else the supplier's own ledger |
| Feed consumption | feed cost account | feed stock account |
| Vaccination / medicine | medicine cost account | medicine stock account |

- The feed and medicine amount is what the document actually issued from stock.
- A missing account refuses the post and changes nothing. Debit and credit may not be the same account.
- Cancelling, correcting or deleting cancels the voucher, whether or not the switch is still on.
- Entries posted before the switch was on, or dated before the cutoff, are not posted afterwards.
- **For the accountant:** the credit side assumes the purchase was first booked to a stock (asset) account.
  If feed or medicine bills are already booked straight to expense, turning this on counts them twice.

## 2. Egg dispatch

- **Owner:** a document that issues stock before the sale. The sale made from it bills the eggs accepted; the
  rest is recorded as **returned to store** or **broken / lost**. **One bill per dispatch.** Direct sales stay.
- **Default:** `LayerEggDispatch` (LED-): date, farm, customer, optional sales order, vehicle, driver, eggs per
  grade. Posting issues them from the farm's egg store. A printable challan, without prices.
- **Default:** the egg-withdrawal hold is checked when the eggs **leave** (on the dispatch), not again at billing.
- A sale that names a dispatch issues no stock. For every dispatched grade, billed + returned + lost must equal
  dispatched. Returned eggs are received back at the value they were issued at. Nothing accepted at all is
  allowed: the bill is then nil and closes the dispatch.
- The bill's farm and customer are the dispatch's, and it cannot be dated before it. Billing is allowed on a
  farm that has since been switched off.
- A dispatch with a bill (any not cancelled) cannot be cancelled: cancel the bill first.
- A sales order's balance counts eggs billed, plus eggs dispatched and not yet billed.
- A later sale return against the bill works as it does now.

## 3. Moving birds from one flock into another

- **Owner:** **any two flocks**, after a warning and with a reason. **Cost moves with the birds.** The
  receiving flock keeps its own breed, age and production standard.
- **Default:** it is the Bird Transfer document with one more field, **Into flock** (blank = same flock, as now).
  The shed may be the same one. Neither flock may be closed.
- The bird ledger books these rows as `flock_move`, apart from transfers within a flock.
- **Default - birds housed:** the receiving flock's birds housed rise by the birds it receives. The giving
  flock's stay as they were, so its mortality percentage is not inflated by birds that left alive. Its cost per
  bird leaves out the birds moved away, as their cost went with them.
- **Cost share:** for each move, `moved / (the giving flock's birds at the end of that day + all it moved into
  other flocks that day)`, applied to each kind of cost the giving flock carries up to the move date (its own,
  plus what it received before that day, less what it gave before that day). Worked out when shown, never
  stored, so a late or corrected entry dated before the move is shared too. Egg and bird revenue does not move.
- **Medication hold (safety):** birds carry their withdrawal with them. A medicine given to the giving flock on
  or before the move date holds the receiving flock's eggs until it ends, through any chain of moves.
