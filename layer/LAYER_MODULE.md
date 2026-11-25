# Layer Farming module

A self-contained module for commercial egg-layer operations. It has its own
branch, farm, shed, breed and flock masters and shares nothing with the broiler
tables. Background and the audit that led here: `../LAYER_MODULE_PHASE0_AUDIT.md`.

**Status: Phase 1 (Foundation), Phase 2 (Rearing), Phase 3 (Egg production) and
Phase 4 (Commercial), Phase 5 (Costing) and the follow-on round (movements and counts, sales orders,
tax and freight, the shared Customer screens, expense posting, budgets, feed schedule, equipment,
PDF and live narration) built. Phase 6 (mobile, offline, alerts) not started.** Nothing is committed or pushed.

Demo data: `python manage.py seed_layer_demo` enters a worked example in
hierarchy (branch -> farm -> shed -> flock -> documents) through the real
workflow, so every screen has something to show. It is idempotent, refuses to
run with DEBUG off unless `--force` is given, and reuses (never creates) the
shared supplier, warehouse, item, account and employee masters.

## 1. Design decisions

| Decision | Choice | Why |
|---|---|---|
| Relationship to broiler | Fully separate app. No Layer model points at any `broiler` model; a test enforces it. | Broiler objects are queried in 60-90 places each; sharing them would leak layer flocks into broiler reports and settlements. |
| Branch (shown as **Unit**) | On screen the top level is called **Layer Unit** (owner's wording); the code keeps the name `LayerBranch` and the url-names `layer_branch_*`, so permissions and data are unchanged. Layer has its own `LayerBranch` master and a Layer Branch tab (owner's decision). Access is granted per Layer branch. | Same reason; and a Layer user's data scope must not depend on the broiler branch list. |
| What is shared | Only organisation-wide masters: `inventory.Warehouse` and `Item`, `account.ChartOfAccount`, `purchase.Supplier` and `ChicksPurchase` (optional link), `hatchery_master.Hatchery`, `hr.Employee`, `environmental_monitoring.Sensor`, auth users and groups. | One supplier list, one item list, one set of people. |
| Bird counts | Never stored. Sum of `LayerBirdLedger`, an append-only table. Opening and closing birds on a daily record are read from it, never kept. | A count can always be traced to documents and cannot drift; a back-dated entry cannot leave a later day stale. |
| Posted documents | Never rewritten in place. Cancelled (reversing rows), or - for users holding the **Edit posted** / **Delete posted** right - corrected or removed through `workflow.amend` / `workflow.remove`, which first append the reversing ledger rows and stock documents and leave a `LayerDocumentLog` entry (who, why, what changed or what the document held). | Users need to fix entries made in error, but the bird ledger and inventory trail must stay append-only, so a correction is reverse-then-repost in one transaction, never an overwrite. |
| Approvals | Draft -> Submitted -> [Verified] -> [Approved] -> Posted, optional steps set per document type. Rearing forms also offer **Save & post** for people who hold both rights. | Not every transaction needs sign-off, and a farm clerk should not click three times. |
| Workflow rights | Own table (`LayerWorkflowPermission`), closed by default for non-admins. | Avoids altering `GroupTabPermission`, which gates all 187 existing tabs. |
| Stock | Layer never writes stock. Posting a feed, health, egg or packing-material document creates ordinary **Stock Issue** / **Stock Receive** documents through `layer/services/stock.py`; cancelling undoes each with the opposite document (a receive is undone by an issue, so it is refused if the eggs have since been used). Each carries a `LayerStockLink` row, and a reversal link points at what it reverses. |
| Eggs | Eggs are inventory. Collection receives the gradeable eggs into the farm's egg store as an "ungraded egg" item; grading issues the ungraded eggs and receives one item per grade; Layer keeps no egg stock of its own. Grading carries the value of the ungraded eggs into the graded ones, so it neither creates nor destroys value. | The inventory has no ledger table: stock is replayed from documents, so this is the only route that keeps every stock report, the negative-stock check and the item's valuation method (standard / weighted average / FIFO / LIFO) correct for Layer stock. |
| Benchmarks | Versioned production standards (Draft / Active / Retired) carrying the stage boundaries, transfer age, minimum uniformity and weight tolerance. The version in force is chosen by effective date. | Benchmarks are data, not code, and a report for last spring must read last spring's numbers. |
| Advice | Readiness, vaccinations due and the egg-sale hold are computed and shown; they never change a document. | AI/analytics and advice must not silently modify operational transactions. |

## 2. Data model

**Phase 1:** `LayerBranch`, `LayerBranchAccess`, `LayerFarm`, `LayerShed`,
`LayerBreed`, `LayerProductionStandard` (+`Line`), `LayerFlock`,
`LayerChickReceipt`, `LayerPlacement`, `LayerBirdLedger`,
`LayerWorkflowConfig`, `LayerWorkflowPermission`.

**Phase 2 (rearing):**

| Model | Purpose |
|---|---|
| `LayerDailyRecord` | One flock in one shed on one day: dead, culled, water, temperature, humidity, lighting. Posting writes mortality / culling rows to the bird ledger. One non-cancelled record per flock+shed+day (database constraint). |
| `LayerFeedConsumption` | Feed (kg) given to a flock in a shed; posting issues it from the farm's feed store. |
| `LayerWeightRecord` | Body-weight sample (size, average, range, uniformity). Moves no birds or stock; judged against the standard. |
| `LayerHealthEvent` | Vaccination or medicine given; posting issues the product from the farm store. Carries the egg withdrawal period. |
| `LayerVaccinationSchedule` | Master: what falls due at what age, by breed or for all breeds, with the usual product and withdrawal. |
| `LayerShedSensor` | Maps an existing environment sensor to a shed; its latest reading is offered as a hint on the daily record. |
| `LayerStockSettings` | The chart-of-account labels for feed and for vaccine/medicine issues (one row). Posting is refused until set. |
| `LayerStockLink` | Append-only link from a Layer document to the Stock Issue it created and to the Stock Receive that reversed it. |

**Movements, sales and costing follow-on:**

| Model | Purpose |
|---|---|
| `LayerBirdTransfer` | Birds of one flock moved between two sheds **of the same farm**. A pair of `transfer` ledger rows; the flock's total and its "birds housed" do not change. Refused beyond what the shed holds or the destination's capacity; cancelling is refused once the birds are no longer in the destination. A flock stays on one farm: moving birds to another farm would change which farm the flock's history belongs to, so it is not offered. |
| `LayerEggTransfer` (+`Line`) | Eggs moved from one farm's egg store to another's, per grade and ungraded. Issued from the first and received into the second at the same value. Refused when the two farms share one egg store. |
| `LayerStockVerification` (+`Line`) | A physical count. Egg items are counted against the farm's egg store, every other item against its feed store; the difference to the books (as of the date) is written off or written on as an ordinary stock document. Items left blank are not touched. |
| `LayerSalesOrder` (+`Line`) | A customer's order for graded eggs. Posting confirms it and moves nothing. Egg sales made against it are checked against what is left per grade; it shows ordered / supplied / to supply and a button to create the sale pre-filled. Cancelling is refused while live sales exist against it. |
| `LayerFlockBudget` | One budget per flock: chicks, feed, medicine, other costs, eggs expected, revenue expected. |
| `LayerFeedSchedule` | By age in weeks: which feed, grams per bird per day, optional protein and energy. A schedule for a breed beats one for all breeds; overlapping weeks for the same breed are refused. Guidance only. |
| `LayerEquipment` | A register of feeders, drinkers, cages, fans, lights, generators and egg belts by farm and shed, with status. |

Existing documents gained: tax (a percentage per egg line, and per spent-hen sale), freight (billed or paid
by the customer) on egg and spent-hen sales, tax carried on returns, an optional `order` on an egg sale, an
expense account on each expense category, and the posting settings gained tax, freight and
expense-credit accounts.

**Phase 5 (costing):**

| Model | Purpose |
|---|---|
| `LayerExpenseCategory` | Master: labour, electricity, litter, transport, repairs, ... |
| `LayerFlockExpense` | A direct cost charged to one flock (category, amount, who was paid). Moves no stock or birds. Allowed on a closed flock, because bills arrive after closure. Not posted to the ledger of accounts. |

Costing itself has no tables: it is read from posted documents (`layer/services/costing.py`).

**Phase 4 (commercial):**

| Model | Purpose |
|---|---|
| `LayerEggRate` | Master: price of one egg of a grade from a date. A customer's own rate beats the general rate; the latest rate that has started applies. |
| `LayerEggSale` (+`Line`) | Graded eggs sold from a farm's egg store to a customer. Posting issues each grade from the store as an ordinary Stock Issue; lines carry grade, eggs, rate, amount. A rate left blank on the form is taken from the rate master. |
| `LayerEggSaleReturn` (+`Line`) | Credit note against a posted sale. Eggs go back into the store at what they cost when issued; the credit is at the price they were sold for. Limited per grade to sold less earlier returns. |
| `LayerCustomerReceipt` | Money received from a customer into a cash/bank account. Moves no stock. |
| `LayerBirdSale` | Spent hens sold out of one shed, per bird or per kg. Writes a `sale` movement to the bird ledger. |
| `LayerFlockClosure` | Ends a flock's cycle; allowed only when no birds remain. Posting sets the flock Closed, cancelling reopens it. One live closure per flock. |
| `LayerPostingSettings` | One row: the ledger-posting switch (off by default), a cutoff date, and the egg-sales, spent-hen-sales and egg-returns accounts. |

**Phase 3 (egg production):**

| Model | Purpose |
|---|---|
| `LayerCollectionRound` | Master: Morning / Evening, etc. Several rounds a day share one flock population. |
| `LayerEggGrade` | Master: a size grade defined by weight band, mapped to its own inventory item. Active bands may not overlap. |
| `LayerPackUnit` | Master: tray / crate / carton and how many eggs each holds (configurable, never hard-coded). |
| `LayerEggCollection` | Eggs from one shed in one round, by class (good, dirty, floor, double-yolk, cracked, broken, soft-shell, abnormal, rejected). Posting receives the gradeable four into the egg store; the rest are written off. One non-cancelled collection per flock+shed+day+round (constraint). |
| `LayerEggGrading` (+`Line`) | Eggs graded at a farm: ungraded in, grade items out, with the rule graded + wasted = used. |
| `LayerEggInspection` | Quality sample; passes or fails against the defect limit in the stock settings. Moves nothing. |
| `LayerEggPacking` | Graded eggs packed into trays/crates; eggs = packs x the unit's size at the time. May issue packing material. Refused if it would pack more eggs than are held loose. |

`LayerStockSettings` also holds the ungraded-egg item, the egg and packing
accounts and the inspection defect limit; `LayerFlock` gained
`opening_eggs_laid` (eggs an opening-balance flock laid before go-live);
`LayerStockLink` gained `receipt` links and `reverses`.

The production standard header gained `brooding_weeks`, `laying_start_week`,
`transfer_age_weeks`, `min_uniformity_pct`, `weight_tolerance_pct` and
`activated_at`; its lines gained `lighting_hours`. The ledger gained
`mortality` and `culling` movements.

Every table carries `created_by/modified_by/created_at/updated_at`.
Field-level history is recorded automatically by the `alerts` audit trail.

## 3. Rules enforced at posting

All inside one transaction, with the flock/shed (and, for stock, the warehouse)
row-locked and every limit re-read under the lock:

- **Placements:** shed capacity; receipt balance; the receipt must be posted;
  the shed must belong to the flock's farm; opening-balance rules.
- **Daily record:** losses cannot exceed the flock's birds in that shed, both as
  of the record date and now.
- **Feed / health:** the farm must have a feed store and the stock account must
  be set; the store must hold enough both as of the date and now, or nothing is
  written. Birds treated cannot exceed the birds in the shed.
- **Cancelling:** reverses the ledger rows, or adds a Stock Receive; a placement
  is refused if later events used its birds; a receipt is refused while it has
  live placements.
- **Egg collection:** the day's eggs for a shed (all rounds together) cannot exceed
  the birds that could have laid - the birds present the day before plus any placed
  that day, counting that day's deaths and culls as still present (a hen lays at most
  one egg a day). Several rounds never count the birds twice.
- **Grading:** every egg is accounted for (graded + wasted = used); the store must
  hold the ungraded eggs both as of the date and now.
- **Packing:** cannot pack more eggs than the store holds loose (in stock less
  already packed); packing material is checked like any other issue.
- **Cancelling anything that put stock in** (a collection, a grading) is refused if
  the eggs have been used or moved on, and then nothing at all is reversed.
- A failed post leaves no ledger rows, no stock document and the document in its
  previous state.

## 3b. Commercial rules (Phase 4)

- **Egg-withdrawal hold.** An egg sale is refused when a flock on the farm is inside a
  medication withdrawal on the sale date, unless a reason for overriding is recorded on
  the sale. Eggs cannot be traced back to a flock once in the store, so the hold applies
  to the flocks that could have supplied them: those with a posted egg collection in the
  14 days up to the sale. A young flock that is not laying never holds up a sale.
- **Stock.** A sale is refused if the store does not hold the grade, as of the sale date
  and now. A return is refused beyond what was sold less earlier returns. A sale with a
  live return cannot be cancelled; cancelling a return takes the eggs out again (refused
  if they have been used).
- **Spent hens.** Cannot sell more birds than the shed holds on the date and now.
- **Flock closure.** Refused while the flock has live birds, or has movements after the
  closure date.
- **Ledger posting** (`layer/services/posting.py`), only while the switch is on and the
  document is dated on or after the cutoff:
  sale `Dr <customer's receivable ledger> / Cr <income account>`; return
  `Dr <returns account> / Cr <customer's receivable ledger>`; receipt
  `Dr <cash/bank account> / Cr <customer's receivable ledger>`. The customer's own ledger
  under Accounts Receivable is created automatically when the customer is saved, so the
  chart's per-customer balances include Layer sales; the income and returns accounts are
  chosen in settings because the chart's Sales and Sales Returns nodes are groups. A
  missing account or customer ledger refuses the post with a message and changes nothing
  (the stock issue rolls back with it). Cancelling, correcting or deleting a posted
  document cancels its voucher and, for a correction, posts a fresh one - whether or not
  the switch is still on.
- Flock closure posts nothing: with no flock cost ledger (Phase 5) there is no cost to
  move. It will gain a posting with Phase 5.

## 3c. Costing (Phase 5)

Derived on demand from posted documents, so a corrected or cancelled document changes
the next look and the cost ledger cannot disagree with its documents.

- **Chicks** - the amount on each posted chick receipt (free chicks cost nothing).
- **Feed / Medicine** - what each posted document actually issued from stock, net of any
  reversal, so a corrected document counts once at its new value.
- **Other** - posted flock expenses.
- **Per-unit:** cost per bird housed; cost per egg = total cost / eggs laid (all classes);
  cost per dozen = cost per egg x 12.
- **Revenue:** spent-hen sales belong to the flock exactly. Egg sales are farm-level and
  eggs are not traced to a flock, so each posted sale (net of its returns) is shared
  between the farm's flocks in proportion to the gradeable eggs each had collected up to
  the sale date. This is an allocation, not a measurement, and the reports say so.
- **Profit** is realised profit: revenue received less costs recorded. Eggs and birds on
  hand are not valued, so a flock that has produced more than it has sold shows a low
  profit until the sales are entered.
- **Not charged to a flock:** packing material and anything issued at farm level; costs
  before go-live for an opening-balance flock (it has no chick receipt).
- **Weekly cost per egg:** weeks start Monday; operating cost = feed + medicine + other
  (chicks are a one-off and left out); also grams of feed per egg.
- Flock closure still posts nothing to the ledger of accounts: moving a flock's cost out
  of inventory and expense accounts is a decision about the chart, not about costing,
  and has not been made.

## 3d. Tax, freight, orders and the shared Customer screens

- **Tax and freight.** Egg sale lines carry a tax %, the sale carries freight with a type (*paid by the
  customer* is not billed; *include in the bill* is added). A sale's total is eggs + tax + billed freight; it
  also stores the eggs-before-tax and tax amounts so posting and costing can tell them apart. A return credits
  the tax that was charged on the same eggs. Spent-hen sales carry the same.
- **Posting with tax.** Sale: Dr customer ledger (total) / Cr income, Cr output tax, Cr freight. Return: Dr
  returns account, Dr output tax / Cr customer ledger. Tax and freight accounts are chosen in the posting
  settings and are only required when a document actually carries tax or billed freight. Flock expenses post
  Dr the category's expense account / Cr the expense credit account.
- **Costing** counts revenue **before tax** (eggs + billed freight, less returns' net), never the tax.
- **Delivery challan.** A printable page for a posted egg sale (no prices): customer, vehicle, driver, grades
  and quantities, signature boxes. It moves nothing: the sale already issued the eggs.
- **Shared Customer screens.** `layer/services/customer_feed.py` hands the Sales app one flat list of posted
  Layer events (egg sales, spent-hen sales, returns, receipts), and `sales/views.py` adds it alongside the
  hatchery and broiler documents in five places: the Customer Ledger statement, the Customer Balance row, the
  closing balance on the customer list, the dated timelines, and the balance shown on receipt forms. A customer
  with no Layer documents is unaffected.
- **Unsold eggs.** Profit is also shown including the farm's unsold eggs at the inventory's book value, shared
  between flocks by gradeable eggs collected. Live birds are not valued. Only available "as of today".

## 4. Figures

**Egg production (`layer/services/eggs.py`)**, read-only and derived from posted
documents and the bird ledger:

- **Average birds** = (birds at the start of the day + at its end) / 2, per shed.
- **Hen-day %** = eggs produced that day (all rounds, all classes) / average live
  birds x 100 - the birds counted once however many rounds there were.
- **Eggs per hen housed** = cumulative eggs / birds originally housed, plus
  `opening_eggs_laid` for an opening-balance flock. This is what breed guides
  publish and what the standard stores.
- **Hen-housed %** = eggs over the last 7 recorded days / (birds housed x days) x 100.
  The specification's "cumulative eggs / birds housed x 100" can be read two ways;
  taken literally it is eggs per 100 hens (e.g. 42,258), not a rate, so both
  readings are provided and labelled.
- **Daily flock reconciliation**: per shed per day, opening + moved in - dead -
  culled = closing, with the day's eggs and hen-day, and a check that the ledger's
  losses equal the posted daily records and that a daily record exists whenever eggs
  were collected.
- **Egg stock by grade and store** is read from the inventory, not kept by Layer.

**Rearing (`layer/services/rearing.py`)**

Read-only and derived from posted documents: stage (Brooding / Growing / Laying
by age against the standard's own boundaries), cumulative mortality and culls
against housed birds, feed g/bird/day over the last 7 days *that had feed
recorded*, latest weight and its variance from the standard for that age,
vaccinations due (upcoming / due / overdue after a 3-day grace; schedules that
fell before the flock was housed are not its to catch up on), the egg-sale hold
(last day of any running withdrawal), and transfer readiness (age, body weight
within tolerance, uniformity, no overdue vaccination). Weeks with no standard
row borrow the nearest earlier row within 3 weeks, never a distant one.

## 5. Pages, URL names and permissions

Every tab code is also the Django url-name, registered in `registry.py` and
spliced into the Web-Access matrix by `user/access.py`. Add / edit / delete
pages are `<base>_add|edit|delete`, checked against that right on the owning
tab. Reports honour the Print right for Excel export (`?export=excel`).

| Section | Tabs |
|---|---|
| Dashboard | `layer_dashboard` (flocks, birds, today's dead / culled / feed, overdue vaccinations, flocks on egg withdrawal, farm and shed populations) |
| Master | `layer_branch_list`, `layer_farm_list`, `layer_shed_list`, `layer_breed_list`, `layer_standard_list`, `layer_vaccination_schedule_list`, `layer_shed_sensor_list` |
| Flock | `layer_flock_list`, `layer_chick_receipt_list`, `layer_placement_list` |
| Rearing | `layer_daily_record_list`, `layer_feed_consumption_list`, `layer_weight_record_list`, `layer_health_event_list` |
| Egg Production | `layer_egg_collection_list`, `layer_egg_grading_list`, `layer_egg_inspection_list`, `layer_egg_packing_list` (masters: `layer_collection_round_list`, `layer_egg_grade_list`, `layer_pack_unit_list`) |
| Sales | `layer_egg_sale_list`, `layer_egg_sale_return_list`, `layer_customer_receipt_list`, `layer_bird_sale_list`; also `layer_egg_rate_list` (master) and `layer_flock_closure_list` (Flock) |
| Costing | `layer_flock_expense_list` (Flock section), `layer_expense_category_list` (master); reports `layer_flock_cost_ledger_report`, `layer_flock_profit_report`, `layer_weekly_cost_report`; a Costing panel on each flock page |
| Movements and orders | `layer_bird_transfer_list`, `layer_egg_transfer_list`, `layer_stock_verification_list`, `layer_sales_order_list`; masters `layer_flock_budget_list`, `layer_feed_schedule_list`, `layer_equipment_list`; reports `layer_budget_report`, `layer_feed_plan_report`; `layer_egg_sale_challan` and `layer_narration_preview` are view-only endpoints |
| Output | Every report has an Excel and a PDF button; every document has a PDF (and browser Print). Both follow the tab's Print right. Forms show a live narration box for documents whose narration is generated (header details only; a narration that names the lines is completed on save). |
| Reports | flock register, placements, bird population, mortality & culling, feed consumption, weight vs standard, vaccinations due, egg production (hen-day), egg grading, egg stock, egg breakage & wastage, daily flock reconciliation, **Layer Sales Register** (sales net of returns), **Layer Customer Outstanding** (egg + spent-hen sales - returns - receipts, by customer, as of a date) |
| Settings | `layer_workflow_settings` (approval steps, workflow rights, **branch access**, **stock accounts**, **egg item, accounts and defect limit**) |

**Correcting posted entries.** Two further workflow rights, **Edit posted** and
**Delete posted** (`LayerWorkflowPermission.can_edit` / `can_delete`, per group and
document type, closed by default), sit on top of the tab's own Edit / Delete rights -
a user needs both. Draft documents keep using the tab rights alone.

- *Edit* (posted only): the document's edit page asks for a reason. In one
  transaction the stored version is reversed (`on_cancel`), the new values are
  validated and saved, and then posted afresh (`on_post`), so every limit - stock on
  hand, birds in the shed, flock open - is checked against the corrected position.
  The document stays Posted with the same number. If any step is refused, nothing at
  all changes. Saving with no change does nothing.
- *Delete* (posted, cancelled, submitted, verified or approved): requires a reason;
  a posted document is reversed first, then removed. The reversing bird-ledger rows
  and stock documents stay, and the log keeps the number and the values the document
  held. A document that other records still refer to cannot be deleted.
- Consequences of reverse-then-repost: a correction is refused where the reversal
  itself is refused - a chick receipt whose birds are placed, eggs already graded or
  packed, a placement larger than the birds still in the shed (so a placement cannot
  be reduced below the birds that have since died; cancel the later records first).
- The detail page shows an *Edit* button and a *Delete this posted entry* box to
  those who hold both rights, plus a **Change history** card; the list shows an edit
  icon on posted rows.

Workflow steps (submit, verify, approve, post, cancel) are gated by the
workflow rights; admins and superusers can always do everything. **Data
scoping** is by Layer branch (`layer/scoping.py`): administrators and groups with
no `LayerBranchAccess` row are unrestricted, otherwise a user sees the union of
their groups' branches (an empty list permits nothing), applied to lists, forms,
detail pages, JSON helpers and reports.

## 6. Tests

```
python manage.py test layer
```

258 tests, 3 of them browser tests. Coverage: formulas and age; receipts, placements, capacity and
receipt limits; atomic failure; cancellation reversals; immutability and
append-only ledgers; every approval-step combination; workflow permissions;
standards parsing, versioning and date lookup; the Layer branch master and
branch scoping; the data-preserving branch migration (both directions); daily
record arithmetic including back-dated entries; feed and health stock issues,
reversals, valuation, shortage and concurrency refusal; weight comparison;
stage, readiness and vaccination due logic; registry integrity (every Layer
url-name is governed by a tab); matrix enforcement; the Phase 2 pages, reports
and Excel export; reconciliation of the demo data with the ledger and with
inventory; egg collection (classes, the one-egg-a-day rule across rounds, stock receipt, cancellation
refused once eggs are graded), grading (conservation, value carried, shortage, all-or-
nothing reversal), inspection, packing (configurable pack sizes, loose-stock limit,
material issue), hen-day and hen-housed calculations, the daily reconciliation and its
failure flags, the Phase 3 screens, forms and reports, and farm-level branch scoping;
and isolation from broiler and from unrelated stock documents.

Browser tests (Playwright) are skipped when Chromium is absent; set
`LAYER_UI_SHOTS=<folder>` to keep screenshots.

If a full-suite run holds the default test database, run Layer tests in their
own: a settings module that sets `DATABASES["default"]["TEST"] = {"NAME":
"test_hitech_layer"}` and `--settings=<module>`. `--parallel` does not work on
this Windows setup.

## 7. Files

New: the whole `layer/` app (models, workflow, scoping, services, forms, views,
urls, registry, exports, admin, templates, migrations `0001`-`0003`, management
command `seed_layer_demo`, tests) and `LAYER_MODULE_PHASE0_AUDIT.md`.

Edited in existing code (six small, additive changes):

| File | Change |
|---|---|
| `Hitech_BIMS/settings.py` | `"layer"` added to `INSTALLED_APPS` |
| `Hitech_BIMS/urls.py` | `include("layer.urls")` |
| `user/access.py` | Layer module spliced into `MODULE_REGISTRY` after Hatchery; its action bases and URL overrides merged |
| `user/middleware.py` | `"layer"` added to `GUARDED_APPS` |
| `user/services/navigation.py` | sidebar icon |
| `templates/main_top_navbar.html` | Layer dropdown after Hatchery |

## 8. Deployment and rollback

Deploy: the standard push-to-main flow; `migrate` applies `0001`-`0015` (`0011` movements and counts; `0012` sales orders, tax and freight, with a data step that fills the new totals of existing sales from the old figures; `0013`-`0014` expense posting and budgets; `0015` feed schedule and equipment; `0010` adds expense categories and flock expenses; `0009` is the Unit label change, no data; `0006` adds the two workflow rights and the document log; `0007` the Phase 4 commercial tables; `0008` the posting accounts). They
create tables and add columns to Layer's own tables only; no existing table is
altered. No new dependency, no environment variable. After deploying, an
administrator must (1) choose the stock accounts, the ungraded-egg item and the
inspection limit under Access & Workflow Settings, (2) set each farm's feed store
and egg store, and (3) define the egg grades (each mapped to an inventory item),
collection rounds and pack units - or the documents that need them refuse to post,
with a message saying which. The alerthub migration drift that already existed is unrelated and
not included.

Rollback: `migrate layer zero` then remove `"layer"` from `INSTALLED_APPS`, the
`include`, and the `user/` and navbar edits. `0002` (own branch master) reverses
by pointing each farm back at the broiler branch of the same name and stops with
a clear message if a farm's branch has no namesake there. Rolling back after data
exists drops Layer's tables and data: take a database backup first. Stock
documents Layer generated live in Inventory; cancel the Layer documents first
(which reverses them) if the module is to be removed cleanly. Existing modules
are unaffected either way.

## 9. Not yet built

- **Phase 6:** mobile screens, offline sync, GPS and photo capture, WhatsApp reports, and analytics / alerts.
- **Posting a flock closure** to the ledger of accounts. With no work-in-progress account in the chart there is
  no sound entry to make; this needs a decision about the chart. (Flock expenses, sales, returns and receipts do post.)
- **Moving birds to another farm.** A flock stays on one farm; bird transfers are between sheds of that farm.
- **Valuing live birds** in the profit figure (unsold eggs are valued).
- **Live narration that names the lines** of a sale or order before saving (header-level text is live).
- A separate dispatch document that issues stock ahead of the sale (the sale issues it; the challan prints it).

## 10. Known limits to confirm

- Scoping is by Layer branch only; there is no separate farm-level scope.
- Maker-checker (the verifier must differ from the submitter) is not enforced.
- Workflow rights default to closed: until a group is granted its steps, only
  admins can submit and post.
- The demo never maps a shed sensor, because the only sensors in the development
  database are hatchery setters and mapping one to a layer shed would mislead.
- Feed quantities are kilograms, as feed stock is held in the ERP; a bag-based
  display would be a presentation change only.
- **Layer is in the shared Customer screens, but not scoped by Layer unit there.** The Customer Ledger and
  balances show all of a customer's posted Layer documents to anyone who can see that customer, as they do
  for hatchery and broiler documents; Layer's own reports honour the Layer-unit scope.
- The egg-withdrawal hold is approximate (see 3b) because stock is not tracked per flock.
- Costing figures are only as complete as what has been entered: a flock with no feed
  documents shows no feed cost, and its profit looks better than it is. The demo data had
  this gap for the laying flock until feed was entered for it.
