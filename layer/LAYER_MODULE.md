# Layer Farming module

A self-contained module for commercial egg-layer operations. It has its own
branch, farm, shed, breed and flock masters and shares nothing with the broiler
tables. Background and the audit that led here: `../LAYER_MODULE_PHASE0_AUDIT.md`.

**Status: Phase 1 (Foundation), Phase 2 (Rearing), Phase 3 (Egg production) and
Phase 4 (Commercial), Phase 5 (Costing) and the follow-on round (movements and counts, sales orders,
tax and freight, the shared Customer screens, expense posting, budgets, feed schedule, equipment,
PDF and live narration) built. Phase 6 (phone API and app screens, alerts, the daily WhatsApp summary, over-the-air updates) is
built, with phone photos and entry location, the phone dashboard and flock page. The Farm and Shed Masters, access
limits, cross-farm moves and inactive-farm rules are built. Not tried on a physical phone yet.** Phases 1-5 and the
follow-on round are commit `ae351f8`, the work after them `8a6a33c`, list pages `911a4c3`, and several-at-once on
the phone, offline files and line-level narration `8db02ea`. Cost posting, egg dispatch, flock mixing and the
different-person check (3c, 3l, 3m, 3n) are later than those commits. Nothing is pushed.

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
| `LayerBirdTransfer` | Birds of one flock moved between two sheds, **on one farm or two** (see 3i). A pair of `transfer` ledger rows; between farms it also takes a vehicle number and the birds that died on the way (a `transit` row at the receiving shed). Refused beyond what the sending shed holds or the receiving shed's capacity; cancelling is refused once the arrivals are no longer there. |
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
- **A closed flock's bird counts cannot change.** The bird ledger refuses any row for a closed flock
  (`LayerBirdLedger.save`), so no posting, and no reversal made by cancelling, correcting or deleting, can bring
  birds back to it; the message says to cancel the closure first. Entries on a closed flock are refused with the
  same advice, and no more chicks can be received for it. Expenses stay open, because bills arrive late. The
  closure itself can be corrected. Edit forms keep a saved record's flock, closed or not.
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
- Flock closure posts nothing (see 3c).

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
  between the flocks that collected eggs **on that farm**, in proportion to the gradeable eggs
  each had collected there up to the sale date (a flock that laid on two farms gets a share of
  both). This is an allocation, not a measurement, and the reports say so.
- **Profit** is realised profit: revenue received less costs recorded. Eggs and birds on
  hand are not valued, so a flock that has produced more than it has sold shows a low
  profit until the sales are entered.
- **Not charged to a flock:** packing material and anything issued at farm level; costs
  before go-live for an opening-balance flock (it has no chick receipt).
- **Weekly cost per egg:** weeks start Monday; operating cost = feed + medicine + other
  (chicks are a one-off and left out); also grams of feed per egg.
- **Cost in the accounts is expensed as it is used** (owner's decision, 28-Nov-2026), behind a switch and
  cutoff of its own (`post_costs`, off by default; Access & Workflow > Ledger Posting). A posted chick receipt posts
  Dr chick cost / Cr the chosen account, else the supplier's own ledger; feed and vaccination / medicine entries post
  the value they issued from stock, Dr cost / Cr stock. A missing account, or the same account on both sides,
  refuses the post and changes nothing. Cancelling, correcting or deleting cancels the voucher.
- **Flock closure posts nothing to the ledger of accounts**, and never depends on accounting: no cost is held in a
  holding (work-in-progress) account that closing would have to move.
- **The books and the flock profit report can still differ.** With cost posting off, the books get no chick, feed or
  medicine cost from Layer (the Purchase module and inventory documents raise no vouchers). With it on, the credit
  side assumes purchases were first booked to stock; bills already booked straight to expense would be counted
  twice. Entries made before the switch, or dated before its cutoff, are never posted. An accountant should settle
  this before either switch is turned on.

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

## 3e. Farm Master (Unit -> Farm -> Shed -> Flock)

A farm stores only what is true of the place. Everything shown about it is worked out when the page is drawn
(`layer/views_farm.py`, `farm_queryset`), each figure as its own subquery so none multiplies another:

| Shown | Worked out from |
|---|---|
| Sheds | the farm's `LayerShed` rows |
| Total capacity | the **sum of its sheds' capacities** (deliberately not a stored second number) |
| Live birds | the sum of the **bird ledger** over the farm's sheds |
| Active flocks | `LayerFlock` rows on the farm with status Active |
| Capacity used | live birds / total capacity |

Stored on the farm (migration `0017`, all additive with defaults): farm type (Own / Leased / Contract), category
(Rearing / Laying / Mixed), state, district, farm manager (an Employee, alongside the existing supervisor), total area in
acres, water source, electricity details, biosecurity class (Low / Medium / High) and remarks; latitude and longitude, address
and the feed and egg stores were already there. `LayerFarmPhoto` (public media) and `LayerFarmDocument` (the **private**
media storage; lease, licence, registration, insurance; optional expiry date) are child rows.

Pages: a register (breadcrumbs, KPI cards, search, Unit / farm type / manager / status filters, pages of 25, a right-side quick-add
drawer), a detail page (figures, map, sheds with a utilisation bar and the flocks in each, active flocks, photographs,
documents, audit stamp) and a sectioned form with a map picker (click or drag a pin, or use the browser's location). A wide
register scrolls sideways on a phone rather than squeezing its columns.

Rules: the Unit scope applies to every page, photo and document (a farm outside a user's units is a 404); photos and documents
need the farm tab's Edit right, a download needs only View; a document is handed out only through a view that checks the farm,
never by its file URL; a farm with sheds cannot be deleted (it can be deactivated). The Farm Master never writes to the bird ledger
or to stock. Capacity is still enforced where birds are placed or transferred (a hard stop with no override).
Remarks are Title-Cased on save by the ERP's global `text_format` rule, as everywhere else.

The phone's Farm form is generated from the same form, so the new fields appear there with no app change.

## 3e-2. Shed Master

Pages (`layer/views_shed.py`): a register (breadcrumbs, KPI cards; search and Unit / farm / shed type / housing /
occupied-or-empty / status filters; pages of 25; quick-add drawer; **Add** opens the several-rows table), a detail page
(figures, fittings, flocks in the shed, equipment, sensors, latest 20 ledger rows with their source documents, audit
stamp) and a sectioned form.

Never stored, worked out from the bird ledger (`services/flock.py`, `shed_stats`, one query for a whole page):

| Shown | Meaning |
|---|---|
| Live birds | the sum of the shed's ledger rows |
| Birds housed | for the flocks in the shed now: placed or opened there, **plus moved in, less moved out** (reversals included). Housed minus live is deaths, culls and sales; a moved bird is never counted in two sheds; a flock that has left does not accumulate |
| Active flock(s) | every flock with birds in the shed (more than one is allowed, as before) |
| Capacity used | live / capacity; the headline figure leaves out sheds with no limit |

Stored (migration `0019`, additive, all optional): feeder type and number, drinker type and number, egg collection
system, remarks. The Unit is the farm's. Individual equipment stays in Equipment Master and sensors in Shed Sensors;
the shed page shows them. The several-rows table leaves the six new fields out; fill them on the shed's page.

Rules: capacity remains a hard stop on placement and transfer in, with no override, and cannot be set below the birds
held. **Reversals are never blocked**, so correcting an old entry in a refilled shed can leave it over capacity; it is
then flagged "Over capacity" on the register and the shed page. A shed with bird history, placements or equipment
**cannot be moved to another farm** (that would carry its history with it). Unit scope applies to every page.

The phone's Shed list now shows Unit, Birds housed, Live birds and Flock(s), and its form has the new fields, with no
app change.

## 3f. Changing a production standard that is in use

Owner's decision: authorised users may edit or delete an **Active or Retired** version directly. Drafts are unchanged.

- **Two keys**, as for posted entries: the Production Standard tab's Edit / Delete right **and** the
  "Production Standard in use" right on the Layer Settings page (its own row, edit and delete only; no group has it
  until granted; administrators always do).
- **A reason is required**; the change is all or nothing; a change that alters nothing is not logged.
- **Audit:** `LayerDocumentLog` (doc type `production_standard`) keeps who, when, why and the version's details and
  weekly rows before and after (or as they stood when deleted). It is shown on the register and the values page.
- **Warnings** come first, on the web and the phone: past dates are compared with the new figures after an edit;
  deleting the Active version does not switch another back to Active; if the breed has no other version its
  comparisons and hen-day / feed alerts stop. The page asks for a final confirmation. To leave past results alone,
  use **New version** (which now asks for confirmation; the old "Header" button is "Edit details").
- Rules live in `layer/services/standards.py` (`change_in_use`, `remove_in_use`); web and phone both call them.

## 3g. Entering several records in one go

As in other modules: shared fields once, then a table with **Add row** / remove (`layer/multi.py`,
`layer_multi_form.html`). On these tabs **Add** on the register opens the table (`layer/multi/<tab>/`), as in other
modules; the table has a **Single entry** button for the one-record form. The single forms' helpers work in the table
too: a scheduled vaccination fills the product, route and **egg withdrawal days**; sheds are limited to those the
flock occupies; a placement shows each shed's room and each receipt's birds left (only that flock's receipts).

- Each row goes through the tab's own form, so it is checked exactly as a single entry, and becomes its own record
  (its own number; edited, corrected or deleted on its own, under the usual rules).
- **All or nothing**, in one transaction. "Save & post all" posts row after row inside it, so limits that only show
  when rows are taken together (shed capacity, birds in a shed, feed or eggs in store, one daily record per shed and
  day, unique names) are enforced, and a failure leaves nothing behind. The failing row is marked.
- A row left as offered is ignored. At most 100 rows. The right needed is the tab's **Add**; "Save & post all"
  also needs the submit and post workflow rights, and is offered only where the single form offers Save & post
  (so Placement is drafts only).
- Which tabs, and their shared fields, are `MULTI` in `layer/registry.py`. Documents: daily record, feed
  consumption, egg collection, weight, vaccination & medicine, egg inspection, egg packing, placement, bird transfer,
  flock expense, customer receipt. Masters: shed, egg rate, vaccination schedule, feed schedule, equipment, egg grade,
  pack unit, collection round, expense category, shed sensor, flock budget.
- Not given a table: documents that already hold lines (egg grading, egg sale and return, sales order, egg
  transfer, stock verification) and one-off events (chick receipt, spent-hen sale, flock closure).
- **On the phone** (section 8b) the same tabs offer **Add several at once** on their list.

## 3h. Attachments

As on the other modules' registers (`layer/attachments.py`): every document register and the Farm register have an
**Attachments** column (first file as a thumbnail, with a count), a **paperclip** in Actions, a View and an Upload
pop-up (several files, caption, browse / paste / drag and drop). Each record page lists its files; every document
entry form has an Attachments box saved with the entry (not the several-rows table). One address per record:
GET lists, POST uploads, DELETE `?attachment=<id>` removes.

- Rights: viewing needs the tab's View, uploading its **Add**, removing its **Edit**; a record outside the user's
  units is not found. **Farms** keep their own rule (Edit to add or remove).
- Only pictures (JPG, PNG, GIF, WEBP) and PDF, 10 MB each, 20 at a time, checked by content as well as name; farm
  papers may also be Word or Excel (the farm form's own checks). A refused file never loses the entry.
- Documents store files in `LayerAttachment` (private media; migration `0020`). Deleting an entry (draft or posted)
  removes its attachment records; as on other modules the stored file itself is left on disk. Attaching never
  changes an entry's figures, and a file added through the form alone needs no correction reason.
- Farms use their existing photographs and documents, so nothing is stored twice. The upload asks what each file is
  and defaults to a **private document**; only "Photograph (of the place)" goes to public media.
- The three certificate fields on a chick receipt are unchanged.
- Phone: the manifest marks which records take files and the limits; record screens show them with Photo / Gallery /
  File. A **new** document is sent with its files in one request (multipart `files`, offered only when the manifest
  says `with_entry`, so a new app never sends them to a server that would drop them), so with no signal both wait
  in the offline queue. The entry and its files are saved in one transaction: if storage fails nothing is saved and
  the retry sends both again. A file that is not acceptable never loses the entry; the answer's `warnings` name it
  (`not_posted` says whether any warning is about posting). Files added to a saved record, or to a farm, still need
  a signal.

## 3i. Moving birds between farms

Design and the owner's decisions: [CROSS_FARM_TRANSFER.md](CROSS_FARM_TRANSFER.md).

- **Where a flock is** comes from the ledger (`services/flock.py`): `farms_holding` (sheds with its birds, plus
  any it moved into or out of that day) and `farm_ids_on` (that, else the farm it was last on, else its starting
  farm). `LayerFlock.farm` is only where it **started** and never changes once birds are recorded;
  `farm_label()` names where it is now ("A + B" while split).
- **Entries** may be made in any shed of a farm the flock was on **on the entry's date**. Feed, medicine and egg
  stock use the shed's farm's stores. More chicks go only to a farm where the flock has birds, or its starting
  farm while it has none.
- **Egg-withdrawal hold** applies to a sale from any farm where a withheld flock collected eggs recently,
  including a farm it has since left.
- **Deaths on the way** count in the flock's cumulative mortality (the flock page says how many). They are on no
  daily record, and the daily reconciliation does not flag them as missing from one. The mortality & culling
  report, "dead today", the mortality alert and the WhatsApp summary add them to the daily records, on the date
  of the move. Like the bird ledger, they count against the **receiving** farm and shed: the report shows them on
  their own line ("died on the way from farm / shed", no opening, closing or dead %), so the sending farm's filter
  does not list them. Anyone who can see the move, from either farm, sees them, once. A cancelled move adds
  nothing. All of these read `rearing.transit_moves()`.
- A move posts nothing to the accounts, as before.

## 3j. Inactive farms

`layer/services/farm_status.py`, applied in `WorkflowDocument.full_clean`, so saving a form, submitting, posting
and correcting all pass through it, on the web, the multi-entry table and the phone alike.

| On an inactive farm | Rule |
|---|---|
| Chick receipt, placement, birds or eggs moved in from another farm | Refused. A chick receipt is refused only when every farm its flock could take the chicks to is inactive |
| New flock, shed, equipment, shed sensor | Not offered in their forms |
| Daily record, feed, weight, vaccine and medicine, egg collection, spent-hen sale, moving birds between its sheds | While the farm has birds |
| Moving birds out | Allowed |
| Egg inspection, grading, packing, egg transfer out, egg sale, sales order, stock verification | While the farm has birds or eggs |
| Sale return, customer receipt, flock expense, flock closure | Always |
| Correcting a posted entry | Always. Checked only if the correction moves it to a different farm or shed |

- A draft or submitted entry is new work: switching the farm off stops it being submitted or posted.
- "While it has birds" means birds now. A late entry for a farm that has since emptied needs the farm switched
  back on.
- **Eggs belong to a store, not a farm.** An inactive farm "has eggs" while its egg store holds egg stock; for a
  store it shares with another farm, only if it has itself collected eggs or had them sent to it. With a shared
  store the eggs cannot be told apart, so such a farm stays open for egg work while that store has any eggs.
- Switching a farm off from the web says what is still there. The dashboard and egg stock report keep showing an
  inactive farm's birds and eggs.
- Every form goes on offering the farm and shed a saved record already names, so it can be corrected. The web's
  placement and daily entry forms keep it through their page script, and the phone asks for the options with
  `?record=<id>`. The same covers a shed that has been switched off, and a flock that has since left the shed.

## 3k. List pages (registers)

Every record and master list is marked `layer-register` and gets the ERP's table tools from
`layer/templates/_layer_register_js.html` (loaded by `layer_base.html`): rows per page, Copy / CSV / Excel / PDF /
Print, Column visibility (remembered, as elsewhere), search and sortable headings.

- **Action is pinned to the right.** On a narrow or zoomed window the other columns scroll sideways under it.
- The export buttons need the tab's **Print** right; without it only Column visibility shows.
- All matching rows are sent together (`layer.ui.listed`, at most 500), so search, sorting and export cover them;
  beyond that the page says so and its filters reach the rest. Reports are not registers and still page by 25.
- Dates printed `24-Nov-2026` sort as dates. A numeric cell with a second line under it carries `data-order`.
- An empty register has no rows; its message is the table's `data-empty`. Do not add a "no records" row.
- New Layer list: mark the table, put Action last, mark its heading `no-sort`, and use `listed`.

## 3l. Egg dispatch

`LayerEggDispatch` (LED-, migration `0026`), Sales menu. For eggs that leave before the bill; a direct egg sale
works as before. Owner's decisions: the bill takes the eggs accepted, the rest are recorded as returned or lost,
and there is **one bill per dispatch**.

- Posting issues the eggs from the farm's egg store (an ordinary Stock Issue) and posts nothing to the accounts.
  The **egg-withdrawal hold is checked here**, when the eggs leave, with the same override reason as a sale.
  A printable challan, without prices.
- The bill is an egg sale with **Dispatch** chosen (`?dispatch=` from the dispatch's "Make the bill"). It issues no
  stock. For every grade, billed + returned + lost must equal dispatched (`LayerEggSaleShortfall`). Returned eggs
  are received back at the value they left at; lost ones need no stock entry. A nil bill (nothing accepted) is
  allowed and closes the dispatch. Same farm and customer, not dated before the dispatch, and the dispatch's sales
  order. Billing is allowed on a farm switched off since. Only the accepted eggs are posted to the ledger.
  The web form offers "returned" and "lost" only for the grades on the chosen dispatch (every grade when a saved
  bill is moved to another dispatch); a direct sale offers neither.
- One bill is enforced by the form, the model and a database constraint over bills that are not cancelled.
- A dispatch with a bill cannot be cancelled or deleted: cancel the bill first, which takes returned eggs out
  again.
- A **sales order's balance** counts eggs billed, plus eggs dispatched and not billed yet; an order with a live
  dispatch cannot be cancelled.
- Farm, shed and unit limits, inactive-farm rules, attachments, narration and the phone work as for other
  documents (the phone draws it from the manifest; it needs no new screen).

## 3m. Moving birds from one flock into another

A Bird Transfer with **Into flock** (migration `0027`; blank = same flock). Owner's decisions: **any two flocks**,
after a warning and with a reason; **cost moves with the birds**; the receiving flock keeps its own breed, age and
production standard.

- A reason is required and neither flock may be closed. The shed may be the same one, and mixing in place takes
  no extra room. The web asks for confirmation, naming differences in breed and age; the record shows them. The
  phone asks too, naming both flocks with breed and age, when the manifest's `confirms` calls for it (one question
  for several entries at once). An app built before it understands `confirms` saves without asking.
- The bird ledger books both ends as `flock_move`. A planned flock that receives birds becomes active.
- **Birds housed** = placed or opened + received from other flocks. Birds moved out are not taken off, so the
  giving flock's mortality percentage is not raised by birds that left alive. Its cost per bird leaves out the
  birds moved away, as their cost went with them.
- **Cost** (`services/costing.py`, `move_share`): `birds moved / (the giving flock's birds at the end of that day +
  all it moved into other flocks that day)` of everything it carries up to the day, head by head. Worked out when
  shown, never stored, so late or corrected costs dated before the move are shared too. The cost ledger names each
  share; the weekly cost-per-egg figure does not count a share as spending. Egg and bird revenue does not move.
- **Medication hold:** a medicine given to the giving flock on or before the move date holds the receiving flock's
  eggs until it ends, through any chain of moves (`rearing._withdrawal_events`).
- Cancelling puts birds and cost back; it is refused if the birds that arrived are no longer there.

## 3n. A different person to check

**Different person** on the Approval Steps tab (`LayerWorkflowConfig.separate_checker`, migration `0028`), set per
document type and **off** by default.

- Whoever **created or submitted** an entry may not **verify or approve** it: the button is not offered and the
  step is refused, on the web and the phone. **Administrators are not excused.**
- It needs Verification or Approval; ticked without either, it is left off and the page says so.
- The record says "Another user must verify this" to someone who would otherwise have had the button (on the
  phone as a "Checking" row, so no app build is needed). Posting, returning to draft and cancelling are as before.
- It does **not** reach corrections of posted entries: those are decided by the Edit posted right (see 9b).
- At least two people with the rights are needed, or entries wait.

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
| Dashboard | `layer_dashboard` (flocks, birds, the day's dead / culled / feed / eggs, overdue vaccinations, flocks on egg withdrawal, farm and shed populations; a date box, today unless changed. For a past day: birds and egg stock as at its end, "flocks with birds" in place of active flocks (a status has no history), medicine given later left out of the figures but not of the egg sale hold; entries awaiting action are always those waiting now. `?date=YYYY-MM-DD`; a bad or future date means today. An inactive farm stays listed, marked inactive, while it has birds on that day) |
| Master | `layer_branch_list`, `layer_farm_list`, `layer_shed_list`, `layer_breed_list`, `layer_standard_list`, `layer_vaccination_schedule_list`, `layer_shed_sensor_list` |
| Flock | `layer_flock_list`, `layer_chick_receipt_list`, `layer_placement_list` |
| Rearing | `layer_daily_record_list`, `layer_feed_consumption_list`, `layer_weight_record_list`, `layer_health_event_list` |
| Egg Production | `layer_egg_collection_list`, `layer_egg_grading_list`, `layer_egg_inspection_list`, `layer_egg_packing_list` (masters: `layer_collection_round_list`, `layer_egg_grade_list`, `layer_pack_unit_list`) |
| Sales | `layer_egg_sale_list`, `layer_egg_sale_return_list`, `layer_customer_receipt_list`, `layer_bird_sale_list`; also `layer_egg_rate_list` (master) and `layer_flock_closure_list` (Flock) |
| Costing | `layer_flock_expense_list` (Flock section), `layer_expense_category_list` (master); reports `layer_flock_cost_ledger_report`, `layer_flock_profit_report`, `layer_weekly_cost_report`; a Costing panel on each flock page |
| Movements and orders | `layer_bird_transfer_list`, `layer_egg_transfer_list`, `layer_stock_verification_list`, `layer_sales_order_list`; masters `layer_flock_budget_list`, `layer_feed_schedule_list`, `layer_equipment_list`; reports `layer_budget_report`, `layer_feed_plan_report`; `layer_egg_sale_challan` and `layer_narration_preview` are view-only endpoints |
| Output | Every report has an Excel and a PDF button; every document has a PDF (and browser Print). Both follow the tab's Print right. Forms show a live narration box for documents whose narration is generated (header details only; a narration that names the lines is completed on save). |
| Reports | flock register, placements, bird population, mortality & culling, feed consumption, weight vs standard, vaccinations due, egg production (hen-day), egg grading, egg stock, egg breakage & wastage, daily flock reconciliation, **Layer Sales Register** (sales net of returns), **Layer Customer Outstanding** (egg + spent-hen sales - returns - receipts, by customer, as of a date) |
| Settings | `layer_workflow_settings` (the Access Control page, see 5c) |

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
workflow rights; admins and superusers can always do everything.

## 5b. Who sees which units, farms and sheds

All of it is in `layer/scoping.py`. A group may have a **unit list** (`LayerBranchAccess`), a **farm list**
(`LayerFarmAccess`) and a **shed list** (`LayerShedAccess`).

- Within a group each list narrows the one above. No list means that level is not limited; an empty list
  permits nothing. A user none of whose groups has any list is not limited, so nobody changes until a list
  is set. Otherwise the user sees what any one of their limited groups allows; a group without a list adds
  nothing and does not lift the limit. Administrators and superusers are never limited.
- A shed list also narrows the farms to those of the listed sheds.
- `RULES` says how each kind of record reaches its farm and shed, and every read goes through
  `scope(user, queryset)`: lists, records, forms and their dropdowns, page helpers, reports and exports, the
  dashboard, attachments, the phone and the alert audience. A model missing from `RULES` raises an error.
  **A new Layer record type must be added to `RULES`.**
- Shed records (daily, feed, weight, health, egg collection and inspection, placement, spent-hen sale, shed
  sensor) follow the shed list. A bird transfer within a farm needs both of its sheds. A move **between farms**
  is seen from either end and changed (edited, approved, cancelled, deleted, files added or removed) only with
  both; from one end the record says "View only". Equipment with no shed follows the farm.
- A shed record belongs to the **shed's** farm, never the flock's, so nothing already recorded changes hands when
  birds move.
- Farm records (grading, packing, egg sales, returns, receipts, orders, stock verification, egg transfers by
  sending farm) follow the farm. Eggs may still be sent **to** any farm.
- A flock is seen by anyone who may see a farm or shed it has ever had birds in (its starting farm while it has
  never been housed), so a farm keeps its past records after the birds leave. What concerns the **whole flock**
  (editing it, chick receipts, closure, expenses, budget) can be added or changed only with access to a farm the
  flock is on now, or was last on (`scope(..., change=True)`); others can still read it.
- **Whole-flock and whole-farm figures are not split by shed**: the flock's totals, costing, laying summary, the
  flock cost and budget reports, egg stock and sales. The flock page says so. Farm pages, the dashboard, bird
  population, hen-day and the shed-wise reports count only the permitted sheds. "Permitted" covers farm and unit
  limits as well as shed lists (`allowed_shed_ids`): a flock can have birds on two farms. A Farm filter narrows
  hen-day to the same sheds as the eggs it counts.
- Adding a place: a person held to a farm or shed list cannot add a farm, and one held to a shed list cannot add
  a shed (it would be outside their own list). The buttons are hidden and the form says why. A person with a unit
  list adds farms in those units; with a farm list, sheds on those farms. A farm or shed moves only between places
  the person holds in full.
- Outside the limits: the daily WhatsApp summary goes to the numbers set for it and covers all farms.

## 5c. The Access & Workflow page

`layer/views_settings.py` (and `layer/views_user_access.py`). Six tabs, each saved on its own: **User
Permissions** (opens first), **Group Permissions**, Approval Steps (see 3n), Stock & Egg Accounts, Ledger Posting,
WhatsApp Summary. A save names its tab; one that does not changes nothing. An address that names a group opens
Group Permissions.

User Permissions works on one person, in three parts that are switched on separately: screen ticks, approval and
posted-entry rights, and unit / farm / shed lists. Each part comes from the person's groups until switched to
**their own**, and then replaces the groups for that part, in Layer only. Settings saved with nothing ticked give
nothing. Stored in `LayerUserAccess`, `LayerUserScreenPermission`, `LayerUserWorkflowPermission`; read by
`workflow.can`, `scoping.access_for` and, for screens, by the ERP's own permission check, which Layer joins through
`user.access.register_module_screen_rights` (`layer/apps.py`; the User module does not import Layer). So the
website, the menus and the phone API follow them.
- Someone on personal permissions for the whole ERP keeps that one list as the answer; the page shows and saves
  only its Layer rows.
- Their own lists start from what their groups reach, so switching takes nothing away until a list is changed.
- Nobody changes their own; administrators cannot be limited. Needs the page's Edit right; screen ticks also the
  User Access Groups edit right; lists also an editor whose own Layer access is unlimited.
- Ticks are saved only with the marker the page adds when its boxes can be changed, so a page whose script did
  not run cannot save a person as having nothing. Saving no screens, or lifting a group's farm limit, asks first.

Group Permissions works on one group: group list (user counts, Administrator / Full access / Farm limits tags),
a matrix of every Layer screen (View, Create, Edit, Delete, Export) with each document's approval rights under
it, and the unit / farm / shed lists. "Allow edit / delete of posted transactions" are shortcuts that set
Edit posted / Delete posted for every document. Reason required and Automatic reversal are shown as always on
and cannot be changed. It stores nothing of its own: screen rights are the Web-Access rows
(`GroupTabPermission`) for Layer's tabs, approval rights `LayerWorkflowPermission`, the lists as in 5b.

A Save bar stays in view on both permission tabs and says whether anything is unsaved; leaving then asks first.
Tick all / Clear all act on the screens the section and search list, never on approval rights.

Safeguards:
- Only an administrator changes a group they belong to; for anyone else the page says why and offers no Save.
- Where the ERP judges a save by the last word of its address, every Layer address that Edit governs is declared
  a change (`PAGE_OPERATIONS` in `layer/registry.py`, handed over in `layer/apps.py`), because Layer's Settings
  screens offer View and Edit alone.
- A group with nothing saved in Web Access may open every screen of the ERP. Its screen ticks stay locked until
  "Limit this group to the screens I tick" is confirmed, with a count of the users who would lose access, and the
  browser asks again on Save. Approval rights and farm lists can be saved without it.
- Screen rights also need the **User Access Groups** edit right. Other modules' rows are never touched, nor the
  Save / Update / Favorite columns of rows that stay.
- Clearing the last tick keeps one row with nothing ticked, so the group is not handed everything back. An access
  profile would also do that but would change which records other modules show, so none is made.
- Someone whose own Layer access is limited cannot change unit, farm or shed lists. Administrator groups are
  left as they are.

**Permission templates** (`LayerPermissionTemplate`): View only, Data entry and Supervisor are built in (none
grants Edit posted or Delete posted, or opens this page); more can be saved from the ticks on screen. Applying
one fills the screen only; nothing changes until Save. They hold no farm or shed lists.

Not built, by choice: change history and comparing groups.

## 6. Tests

`test_record_farm.py` changes a flock's farm behind the system's back and checks nothing recorded moves with
it; `test_cross_farm.py` covers real moves: split and whole flocks, stores, withdrawal holds, revenue,
capacity, deaths on the way, cancel and correction, farm-limited users on web and phone.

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

Deploy: the standard push-to-main flow; `migrate` applies `0001`-`0028` (`0028` adds the different-person switch; `0027` adds a transfer's destination flock; `0026` the egg dispatch tables and the
sale's link to one; `0025` the cost posting switch and accounts; `0024` adds the vehicle number and deaths on the way to bird transfers and the
`transit` bird movement; `0023` is the entry-location table; `0022` is the permission-template table; `0021` is the two farm and shed access tables; `0020` is the attachment table; `0019` adds six optional columns to the shed for the Shed Master; `0018` only widens two lists of allowed values for the standards right and log; `0017` is the Farm Master: ten new farm columns and the photo and document tables, additive and reversible; `0016` the daily-summary settings; `0011` movements and counts; `0012` sales orders, tax and freight, with a data step that fills the new totals of existing sales from the old figures; `0013`-`0014` expense posting and budgets; `0015` feed schedule and equipment; `0010` adds expense categories and flock expenses; `0009` is the Unit label change, no data; `0006` adds the two workflow rights and the document log; `0007` the Phase 4 commercial tables; `0008` the posting accounts). They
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

## 8b. The phone app (Phase 6, in progress)

The phone holds no copy of Layer's screens. `layer/api.py` (mounted at `/api/v1/layer/`) describes them and the app
(`mobile/src/layer/`) draws what it is told, so **a change to Layer does not need an app rebuild**.

- `manifest` returns the menu and, for every document, its fields (name, label, type, required, limits, choices or
  a picker link, which picker narrows which). It is generated from the same registry and Django forms as the web
  pages, per user: the web matrix AND the Mobile Access "Layer" switch decide what appears. It carries a version;
  `?have=<version>` answers "unchanged".
- Documents: list, detail, create (draft, or `then=post`), change a draft, correct a posted one (`amend_reason`),
  workflow steps, delete. All go through the web's forms, model checks, workflow and stock/posting services.
  Creates use the app's offline queue (Idempotency-Key), so entries made with no signal are sent later.
- Masters (read-only), reports (the web report's own rows as data, same filters) and report-filter lookups.
- **Several at once** (`POST <kind>s/<key>/batch`, `{"rows": [...], "then": "post"}`): offered on the tabs in
  `MULTI` to those with the tab's Add right; the manifest's `multi` names the shared and per-row fields. Every row
  goes through the tab's own form. All rows are saved or none (a refused row is named: `row_<n>` and a one-line
  summary). With **Save & post** all are posted or none, but unlike the web, where the page keeps what was typed,
  a batch that cannot be posted is **kept as drafts** with the reason - it may have waited hours for a signal.
  Document batches use the offline queue; master batches, like single masters, need a signal. Each new field
  entry in a batch records the phone's position.
- **Fill-in rules** (`fills` in the manifest: field -> chosen value -> values) are applied by the app when a field
  changes. A scheduled vaccination fills kind, product, route and **egg withdrawal days**; before this the phone
  did not, so a scheduled vaccine could be saved with no withdrawal and the egg-sale hold would not apply.
  Entries filed from a phone before this change should be checked.
- Field types the app draws: text, textarea, number, decimal, date, time, boolean, select (photo/file are skipped).
  A new field of these types, a renamed label, a new document or report appears on phones with no build. Only a new
  *kind* of input, a new phone capability, or a bespoke screen needs one.
- Mobile Access: `layer` is a module switch only. Layer screens are deliberately not in `PHONE_SCREENS` (that list is
  mirrored into the app's code and would need a rebuild each time).
- **Order on the phone:** Layer follows Hatchery, as on the web (`MOBILE_MODULES`; the server sends the order, so no
  build is needed). A group whose Mobile Access order was saved before Layer existed has no position for it:
  `module_order` puts such a module behind the nearest module before it in the registry, not at the bottom. A
  position an administrator saves for Layer wins.
- **Dashboard and flock page** (`layer/phone_pages.py`, `pages/dashboard`, `pages/flock/<id>`): sent as blocks
  (`figures`, `facts`, `list`, `note`, `actions`) whose taps lead to a `page`, `form` (with starting values),
  `list`, `detail` or `report`. The app leaves out a block kind or a destination it does not know, so wording,
  order and contents change with no build; a new block kind needs one. The figures come from
  `layer/services/overview.py`, which the web dashboard and flock page use too. A tap is sent only to someone
  who may follow it. The flock list on the phone opens the flock page, where Edit and the day's entries are
  offered. The last copy of a page opens with no signal. A page that carries `date`
  (`{param, value, today}`, the dashboard) gets a date box, and the app asks again with that query parameter.
- **Entry location** (`LayerEntryLocation`, migration `0023`, `layer/services/location.py`): for the documents
  in `LOCATION_DOCS` (field entries, not office ones) the phone reads its position while the form is filled in
  and sends it with a **new** entry. It is optional - no fix, no permission or a bad figure never stops a save.
  It is written once (a later edit does not move it), goes when the entry is deleted, and shows on the web and
  phone record pages with accuracy, the distance from the farm when the farm has coordinates, and a Google Maps
  link (opened only when tapped). A farm's or unit's latitude and longitude can be filled with "Use my current
  location". Entries made on the web, including several at once, have no location.
- **Offline**: a queued entry keeps its position and files and is filed once however often it is sent
  (Idempotency-Key). An entry the ERP refuses now shows its reason in the Sync Center, for every module.
  When **Save & post** cannot post, the server keeps a draft and answers with `warnings`; the app now keeps such
  a sent entry under **"Sent, but check these"** in the Sync Center, counted in the header, until it is
  dismissed. This is in the shared sync engine, so it covers any module whose answer carries warnings.
- **Permissions**: with Layer switched off under Mobile Access every Layer address refuses or answers empty.
  The report-filter lookups used to answer anyone signed in; they now need a Layer report on the phone, and the
  customer list needs the Layer Sales Register.
- Not tried on a physical phone yet (camera, location, offline).

## 9. Not yet built

- **Posting a flock closure** to the ledger of accounts: nothing to post, by the owner's choice of expensing cost
  as it is used (see 3c).
- Splitting a flock's costs between farms; moving feed or eggs automatically with the birds. (Birds can move into
  another flock, see 3m.)
- **Valuing live birds** in the profit figure (unsold eggs are valued).
- Several bills for one dispatch (see 3l: one bill, by decision).

The live narration preview names the lines (and totals) of gradings, sales, orders, returns, egg transfers and
stock counts before anything is saved, and needs the View right on that document's tab. A draft stock count says
what was counted; differences appear once it is posted.

## 9b. Decided: who may change a posted entry

Confirmed by the owner: a user without the **Edit posted** / **Delete posted** workflow right can never change a
posted entry, on the web or on the phone. Both keys are required (the Web-Access tab right and the Layer workflow
right) and that stays. To let someone correct posted entries, grant those rights to a supervisor group on the
Layer Settings page. Not built, by decision: dropping the second key, or a request-and-approve flow through
Change Requests.

## 10. Known limits to confirm

- Farm and shed lists limit what is listed and opened; whole-flock and whole-farm figures are not split by shed (see 5b).
- A different person checks an entry only where that is switched on (3n); it is off until someone ticks it, and
  a correction of a posted entry is not checked again.
- Workflow rights default to closed: until a group is granted its steps, only
  admins can submit and post.
- The demo never maps a shed sensor, because the only sensors in the development
  database are hatchery setters and mapping one to a layer shed would mislead.
- Feed quantities are kilograms, as feed stock is held in the ERP; a bag-based
  display would be a presentation change only.
- **Layer is in the shared Customer screens, but not scoped by Layer unit there.** The Customer Ledger and
  balances show all of a customer's posted Layer documents to anyone who can see that customer, as they do
  for hatchery and broiler documents; Layer's own reports honour the Layer unit, farm and shed lists.
- The egg-withdrawal hold is approximate (see 3b) because stock is not tracked per flock.
- Costing figures are only as complete as what has been entered: a flock with no feed
  documents shows no feed cost, and its profit looks better than it is. The demo data had
  this gap for the laying flock until feed was entered for it.
