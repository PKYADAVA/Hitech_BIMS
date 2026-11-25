# Layer Farming Module — Phase 0 Architecture Audit

Audit of the existing Hitech BIMS ERP as the foundation for the Layer Farming
module. The audit itself changed no code. **Update 2026-11-25:** the owner chose
a fully separate module (section 11, decision 1), and Phase 1 has been built on
that basis - see `layer/LAYER_MODULE.md`. Decisions still open are marked in
section 11.

Everything below was read from the code or measured against the local database
on 2026-11-24. Where something could not be verified it is listed in section 13
instead of being guessed.

---

## 1. Headline findings

1. **The stack is not the one the brief describes.** There is no React web ERP,
   no desktop application and no hybrid packaging in this repository. The web
   ERP is a Django 4.2.6 monolith rendering server-side templates (Bootstrap 5,
   jQuery, DataTables, Select2). The mobile app is Expo / React Native with an
   offline SQLite queue. Deliverables 8 and 9 ("React screens", "desktop
   compatibility") are re-scoped in section 10.
2. **Inventory has no stock ledger.** Stock is computed by replaying roughly ten
   document types. A new stock-moving document that nobody wires into those
   replays is invisible to every stock report. This is the single biggest
   integration constraint, and it has a clean way round (section 5.1).
3. **Sales invoices neither move stock nor post to the general ledger.** The
   brief's "use existing accounting and inventory transaction services" for egg
   sales cannot be met by reusing the Sales Invoice alone (section 5.2).
4. **Layer is already anticipated in the data model.** Shed type "layer",
   bird categories "Layer" and "Commercial Layer", and farm type "own" all
   exist. Nothing else Layer-specific does.
5. **The permission matrix has 8 actions, not the 10 the brief asks for**, and
   three of the 8 are not enforced. Submit / Verify / Approve / Post / Cancel /
   Export do not exist (section 5.4).
6. **Migration baseline is not perfectly clean.** `makemigrations --check`
   already reports one pending migration in `alerthub` (an altered `rule_key`
   choices field) that predates this work. Layer migrations must not absorb it.
7. **One architectural decision dominates Phase 1**: whether a Layer flock is
   anchored on the existing `BroilerBatch`. 62 call sites iterate batches
   (section 4). Recommendation and alternative are in section 11, decision 1.

---

## 2. Verified architecture

| Concern | What exists (verified) |
|---|---|
| Backend | Django 4.2.6, 16 domain apps at repo root, each with models / views / urls / templates. All included at root path in `Hitech_BIMS/urls.py`. |
| Database | One PostgreSQL database, psycopg3. Dev: discrete `DB_*` vars. Prod: `DATABASE_URL`. `BigAutoField`, `USE_TZ=True`. 388 migrations applied locally. |
| Web UI | Server-rendered Django templates. Shared `base.html`, `_subnav.html`, top navbar. `main.js` auto-upgrades every `select.form-select` to Select2 (never add per-page init). Static edits need `collectstatic` (WhiteNoise serves `staticfiles/`). |
| Auth (web) | Django session auth. `/login/`, 8h sessions. |
| Auth (mobile) | JWT (simplejwt) with refresh rotation and blacklist, under `/api/v1/`. |
| API | Two styles coexist. (a) Plain `View` + `JsonResponse` behind session auth for web (`account/api_views.py`). (b) DRF + drf-spectacular under `/api/v1/` for mobile, each app exposing `register(router)` plus `api_write.py`. **DRF is in use**; the older tracking analysis saying otherwise is out of date. |
| Mobile | `mobile/` Expo app. Resource catalog (`config/catalog.ts`) drives generic list/detail screens. Offline queue (`offline/engine.ts`, `queue.ts`, SQLite). Idempotency keys (`api.IdempotencyRecord`), device heartbeat (`api.DeviceSyncState`), GPS (`capture.ts`), photo upload. 24 jest test files. |
| RBAC (web) | `user/access.py` `MODULE_REGISTRY` (11 nav modules, 187 tabs). Per-Group action matrix on `GroupTabPermission`; enforced by `WebAccessMiddleware`; nav hiding by context processor. |
| RBAC (mobile) | `GroupMobileAccess` + `GroupMobileTabPermission`; subtractive on top of the web matrix; enforced in `api.auth.PermissionsView` and `MatrixPermission`. |
| Data scoping | `user/services/scoping.py` — Branch / Line / Farm / Sector / Customer-group / Supplier-group; `scope_queryset`, `scope_multi`, `scope_any`. Employee profile overrides group scope. |
| Audit | `alerts` app records create/update/delete for **every** model (`TRACK_ALL_MODELS=True`), so new models are audited automatically. `account.AccountAuditLog` is the precedent for explicit old/new-value audit. |
| Alerting | `alerthub` — rule catalog, detectors, notification fan-out, workflow, SMS/push dispatch. Extensible by adding rules to `alerthub/catalog.py`. |
| Messaging | `notification` app — SMS and WhatsApp templates, messages, settings. Per-register "Send WhatsApp" exists on Chick Sale, Delivery Challan, Chick Receipt. |
| Numbering | `Hitech_BIMS/minting.py` — unique-violation retry inside a savepoint. Document numbers are per-model (`trnum`, `entry_no`, `bill_no`). |
| Scheduling | None in-process. OS scheduler runs management commands; Postgres row locks for overlap (`environmental_monitoring.PollLock`, `tracking.SyncLock`). Single Gunicorn worker, LocMemCache (per-process). |
| Deploy | DigitalOcean App Platform; spec lives in the DO dashboard; **push to main = production deploy**. Production DB receives migrations at deploy time. |
| Exports | Excel via openpyxl, written per report as a private `_*_excel` function. PDF via reportlab appears in `sales/views.py` only; elsewhere "PDF" means a print stylesheet on an HTML page (46 templates). **There is no shared export service.** |
| Tests | 188 Python test files, 24 mobile jest files. Baseline run recorded in section 12. |

---

## 3. Reusable components

### 3.1 Reuse as-is (no schema change)

| Brief item | Existing component |
|---|---|
| Branch, region, supervisor | `broiler.Branch`, `Region`, `Supervisor` (1:1 `hr.Employee`) |
| Layer farm | `broiler.BroilerFarm` with `farm_type='own'` (needs a company `Farmer` record — data, not schema) |
| Layer shed | `broiler.BroilerFarmShed` — `shed_type='layer'` exists; has length/width/sq-ft/capacity/occupied/organization_centre |
| Bird type | `broiler.BirdCategory` (Layer, Commercial Layer already seeded locally) |
| Breed | `broiler.Breed` (FK to category) |
| Feed, medicine, vaccine, egg, packing material, equipment, consumables | `inventory.Item` + `ItemCategory`, with `valuation_method`, `standard_cost_per_unit`, storage/consumption UOM |
| Warehouse / egg store / feed store | `inventory.Warehouse` — auto-creates an Inventory sub-ledger in the COA |
| Chick supplier, hatchery | `purchase.Supplier`, `hatchery_master.Hatchery` |
| Chick purchase | `purchase.ChicksPurchase` + `ChicksPurchaseItem` (already has farm/batch/placement fields) |
| Customer, rates | `sales.Customer`, `CustomerGroup`, `SalesPriceMaster` |
| Employees, shifts, departments | `hr.Employee`, `Shift`, `Department`, `Designation` |
| GPS verification, geofence, live location | `tracking` app (`EmployeeGpsAttendance`, `EmployeeGeofence`, `EmployeeLiveLocation`) |
| Cost centres | `account.OrganizationCentre` |
| Chart of accounts, vouchers | `account.ChartOfAccount`, `Voucher` / `VoucherLine`, `account.services.journal` |
| Audit | `alerts` app (automatic) |
| Alerts | `alerthub` rules + notifications |
| Photos, GPS, offline, idempotency (mobile) | `mobile/src/offline/*`, `capture.ts`, `api.IdempotencyRecord` |
| Dropdown masters | `picklist` app — candidate for light masters (collection round, expense category); suitability to be confirmed in Phase 1 |

### 3.2 Reuse as a pattern (copy the shape, new tables)

| Need | Template to follow |
|---|---|
| Daily flock transaction | `broiler.DailyEntry` (+ photos, GPS fields, `entry_no`) and the mobile `DailyEntryGridScreen` |
| Medicine/vaccine consumption | `broiler.MedicineVaccineEntry` |
| Costing engine | `broiler/services/production_cost.py` and `production_pl.py` (cost-side and P&L split, `_div` returns None not zero) |
| Ledger posting with enable flag and cutoff | `broiler/services/gc_posting.py` + `GCPostingSettings` (`enabled`, `cutoff_date`) |
| Warehouse-located sale that reduces stock | `hatchery.ChickSale` + `DeliveryChallan` + `ChickSaleReceipt` |
| Versioned standards | `broiler.BreedStandard` (age → body weight / feed / FCR) — shape only; layer needs different columns |
| Sensor ingestion | `environmental_monitoring` Hub / Sensor / SensorReading |
| Posting guard, immutability | `account.services.journal` — posted vouchers immutable, cancelled never deleted |
| Edit-request approval | `hatchery.ChangeRequest` (pending / approved / rejected) |
| Narration | `account.NarrationSettings` and narration service |
| Report scoping | `user/services/scoping.py` helpers; precedent tests `test_report_scoping.py` |

### 3.3 Name collisions to avoid

`hatchery.EggPurchase`, `EggGrading`, `TraySetting`, `HatchEntry` are for
**hatching eggs** in the hatchery. Layer table-egg grading is a different
domain. All Layer models live in a new app with a `Layer` prefix, and UI labels
say "Table Egg" where the two could be confused.

---

## 4. The BroilerBatch question (drives Phase 1)

`BroilerBatch` is not just a master. It is the identity that stock documents
point at when the location is a farm. `StockTransfer`, `StockIssueItem`,
`StockReceiveItem` and `InventoryAdjustment` all carry `farm` + `batch`, and a
transfer into a farm **requires** a batch (validated in the model and covered by
`test_transfer_batch_required.py`).

Measured exposure of the broiler objects:

| Object | Query sites outside tests/migrations |
|---|---|
| `BroilerBatch.objects` | 62 across 20 files (30 in `broiler/views.py`) |
| `BroilerFarm.objects` | 93 |
| `DailyEntry.objects` | 90 |
| `shed_type` references | 23 (16 in `broiler/views.py`) |

Consumers include growing-charge settlement, production P&L, lifting reports,
dashboard widgets, mobile stats and the farm route planner. A Layer flock that
appears as a plain `BroilerBatch` would show up in every one of them.

Three ways to resolve this are laid out in section 11, decision 1.

---

## 5. Integration findings

### 5.1 Inventory (the replay problem)

- No ledger table. Balances come from `inventory.models.warehouse_item_stock`,
  `inventory/services/item_summary.py::_collect`, and
  `inventory/services/valuation.py::warehouse_inflow_layers`. All three
  enumerate the same document types independently.
- Warehouse inflows counted: general purchase, chicks purchase, hatching-egg
  purchase, stock transfer in, stock received, "Add" adjustment. Outflows:
  transfer out, stock issue, "Deduct" adjustment, chick sale.
- Farm locations additionally replay daily-entry feed and medicine consumption.
- **Negative stock is blocked** on feed (daily entry and stock transfer, tested
  in `broiler/test_negative_stock.py`) and reported by Inventory > Negative
  Stock Check. This matches the brief's "prevent negative stock" rule; it does
  not need a new policy.
- Valuation honours Standard / Weighted Average / FIFO / LIFO per item.

**Recommended integration route:** Layer never writes stock itself. Each Layer
transaction, when posted, generates a normal `StockReceive` (egg production),
`StockIssue` (feed, medicine, packing material consumed), `StockTransfer`
(egg stock transfer) or `InventoryAdjustment` (breakage, physical-count
variance), carrying a source reference back to the Layer document. The Layer
farm's feed and egg stores are ordinary `Warehouse` records. Result: no edit to
`warehouse_item_stock`, `_collect` or the valuation engine, no duplicate ledger,
and every existing stock report, negative-stock check and valuation works on
Layer stock on day one. Grade-wise egg stock falls out naturally if each grade
is an `Item`.

Limit: this route puts Layer stock in warehouses, not on a flock-level farm
location. Feed issued from a warehouse is attributed to a flock by the source
reference, not by the farm/batch columns. Flock-level feed cost therefore comes
from Layer's own cost ledger (fed by the source links), not from
`item_summary`'s farm view.

### 5.2 Commercial and accounting

- `SalesInvoiceItem` has **no location**. The code says so explicitly
  (`valuation.py`): "sales in this system are not recorded against a warehouse".
  A Sales Invoice does not reduce stock.
- No `sales` or `purchase` code calls `account.services.journal`. Callers today:
  the Journal/Voucher UI, petty expense, and growing-charge posting.
- `hatchery.ChickSale` is the one sale that **is** warehouse-located and **is**
  replayed as an outflow.

Consequences for Phase 4:

- Egg sale = a Layer sale document modelled on `ChickSale` (warehouse, delivery
  challan, vehicle, driver), generating a `StockIssue`, plus an optional link to
  a `SalesInvoice` for the customer ledger and GST paperwork.
- Ledger posting follows the `gc_posting` precedent: a settings row with an
  `enabled` flag and a `cutoff_date`, vouchers created through
  `journal.create_voucher`, amendments by cancel-and-repost.
- Project policy (recorded in memory): **journal posting is never auto-extended
  to a module; only on explicit request.** The brief's "accounting integration
  works" is an explicit request for Layer, but the exact scope is still a
  decision (section 11, decision 5).
- Narration engine policy is the opposite: wire it into every new voucher /
  transaction model as part of building it.

### 5.3 HR and supervision

- `hr.Attendance` has no GPS or photo. GPS attendance lives in
  `tracking.EmployeeGpsAttendance`; Layer reuses it.
- `hr.Department` exists (the earlier tracking analysis said it did not).
- `broiler.Supervisor` is branch-scoped and 1:1 with `Employee`.
- **No daily task or checklist model exists** anywhere. Inspection checklist,
  daily farm tasks and biosecurity checklist are new tables.

### 5.4 Permissions and workflow

- Matrix actions: view, add, edit, delete, print, save, update, favorite.
  `save`, `update`, `favorite` are declared unenforced.
- No Submit / Verify / Approve / Post / Cancel / Export action.
- No generic workflow engine. Existing status patterns are per-model:
  `Voucher` Draft/Posted/Cancelled, `OrganizationCentre.approval_status`,
  `ChangeRequest`. `alerthub/workflow.py` is for alert state, not documents.
- Extending `GroupTabPermission` with six more columns would alter a core table
  used by all 187 tabs. Recommended instead: a `layer`-owned permission table
  (group × document type × workflow action) and a reusable workflow mixin.
  Existing tab permissions still gate screen access; scoping reuses
  `scope_queryset`.

### 5.5 IoT and mobile

- `environmental_monitoring.Sensor` links only to `hatchery_master.Setter`.
  Brooding temperature needs a shed link. A Layer-side mapping table
  (shed → existing Sensor) avoids touching that app.
- The brief's "existing gateway architecture" is the Tapo H100 hub push/poll
  collector. Anything else (a different gateway) is not present.
- Mobile can add Layer resources through `catalog.ts` config for lists and
  details. Production entry, grading and checklist need custom screens in the
  style of `DailyEntryGridScreen`. The offline queue, idempotency keys, sync
  chip and sync centre already exist.

---

## 6. Database impact assessment

### 6.1 Existing tables

| Change | Needed? |
|---|---|
| Alter / drop / rename any existing table | **No.** |
| New nullable columns on existing tables | None required under the recommended route. Optional ones are listed in section 11. |
| New rows in existing tables | Seed `Item` rows for egg grades and packing; one company `Farmer`; `BirdCategory` rows already exist. Data, not schema. |
| New `MODULE_REGISTRY` entries | Code only; `GroupTabPermission` rows are created when groups are edited. |
| Pending drift | `alerthub` 0010 (unrelated). Do not bundle. |

### 6.2 New app and tables

New root-level app `layer`, default Django table names (`layer_<model>`),
matching the convention used by every domain app. The brief's suggested names
map as follows; explicit `db_table` is used only where it improves clarity.

| Suggested | Decision |
|---|---|
| layer_flock_master | `LayerFlock` — extends or wraps the batch anchor (decision 1) |
| layer_chick_receipts | `LayerChickReceipt` — links to `purchase.ChicksPurchase`; multiple receipts per flock |
| layer_placements | `LayerPlacement` |
| layer_flock_allocations | `LayerFlockAllocation` (flock × shed, quantity, date range) |
| layer_daily_population | `LayerDailyPopulation` — one row per flock per day; the reconciliation record |
| layer_daily_production | `LayerDailyProduction` — header per flock/day/round, unique per round |
| layer_egg_collection | folded into production lines, with `LayerCollectionTransfer` |
| layer_egg_grading | `LayerEggGrading` + lines |
| layer_egg_packing | `LayerEggPacking` + lines (config-driven conversion) |
| layer_egg_inventory_movements | **Not created.** Egg stock is the existing inventory (section 5.1). Layer keeps only a source-link table. |
| layer_feed_consumption | `LayerFeedConsumption` → generates `StockIssue` |
| layer_feed_schedules | `LayerFeedSchedule` |
| layer_weight_records | `LayerWeightRecord` |
| layer_mortality, layer_culling | one `LayerBirdEvent` table (type column), feeding the population record |
| layer_vaccination, layer_medicine_usage, layer_disease_records | `LayerVaccination*`, `LayerTreatment`, `LayerDiseaseRecord` |
| layer_flock_transfers | `LayerFlockTransfer` with paired source/destination lines |
| layer_flock_expenses, layer_flock_cost_ledger | `LayerFlockExpense`, `LayerCostLedger` (append-only) |
| layer_sales_links | `LayerSaleLink` (source links into stock issue, invoice, voucher) |
| layer_flock_closure | `LayerFlockClosure` |

Additional tables the brief implies but does not list: `LayerProductionStandard`
(+ version header), `LayerEggGrade`, `LayerCollectionRound`, `LayerFeedSpec`
(+ nutrient lines), `LayerWorkflowConfig`, `LayerWorkflowPermission`,
`LayerChecklist*`, `LayerVisitorLog`, `LayerShedSensor`, `LayerPostingSettings`.

Conventions applied to all of them: `created_by/modified_by`, `created_at/updated_at`,
indexes on (flock, date) and (farm, date), unique document numbers via
`minting.py`, `CheckConstraint`s for non-negative quantities, soft-cancel by
status (not row deletion) for posted documents, transactions with
`select_for_update` on the flock row for every population or stock change.

**Rollback:** every migration is reversible and additive. Dropping the `layer`
app's tables removes the module without touching any existing table. Generated
`StockReceive` / `StockIssue` rows are cancelled by reversal documents before a
module is ever removed; a rollback runbook is a Phase 1 deliverable.

---

## 7. Module dependency map

```
                         ┌──────────────────────────── user (RBAC, scoping, mobile access)
                         │                                   │ gates every screen/API
                         ▼                                   ▼
   broiler masters ──►  LAYER APP  ◄── hr / tracking (employees, shifts, GPS attendance)
   Branch Region        │  │  │
   Farm Shed Breed      │  │  └──► alerthub (rules/notifications) ──► notification (SMS/WhatsApp)
   BirdCategory         │  │
                        │  └──► environmental_monitoring (via LayerShedSensor mapping)
                        │
          ┌─────────────┼───────────────────────────────┐
          ▼             ▼                               ▼
  purchase.ChicksPurchase   inventory (StockReceive / StockIssue /     sales (Customer, Rates,
  supplier, hatchery        StockTransfer / InventoryAdjustment,       SalesInvoice, Receipt,
  (chick receipt)           Item, Warehouse, valuation, neg-stock)     CreditNote)
                                      │                                      │
                                      ▼                                      ▼
                              account (CompanyProfile, OrganizationCentre, ChartOfAccount,
                                       journal service, narration, FinancialYear lock)
                                      ▲
   api/v1 (DRF, JWT, idempotency) ◄───┴───► mobile/ (catalog.ts, offline queue, capture.ts)
```

Direction of dependency: Layer depends on the others; **nothing existing
depends on Layer**. That is what keeps the change non-breaking. The one
exception is the optional broiler-side filtering in decision 1.

---

## 8. Risks

| Risk | Severity | Mitigation |
|---|---|---|
| Layer flock leaks into broiler screens/reports (62 batch sites) | High | Decision 1; add a regression test that broiler reports are unchanged with a layer flock present |
| Stock invisible to reports if written outside the document types | High | Route all stock through existing documents (5.1) |
| Egg sale appears to "work" but never reduces stock or posts | High | ChickSale-style sale document plus tests that assert stock and voucher effects (5.2) |
| Prod deploy runs migrations automatically on push to main | High | Additive-only, reversible migrations; behaviour behind feature flag; user approves every commit and push |
| Double posting of costs already in accounting | Medium | Cost ledger stores source links; ledger posting and cost allocation read the same source rows; unique constraint on (source, cost head) |
| Population drift between rounds | Medium | One population row per flock/day; production rounds reference it, never copy it; reconciliation check in tests |
| Migration drift in `alerthub` conflated with Layer | Low | Keep separate |
| LocMemCache is per-process | Low | No cross-process state in cache; locks in Postgres |
| Log rotation on Windows drops records | Low | Dev only; do not treat a missing log line as proof a path did not run |
| No shared export service | Low | Small Layer helper using openpyxl and print templates; existing reports untouched |

---

## 9. Corrections to the brief

| Brief says | Reality | Plan |
|---|---|---|
| React web ERP | Django templates | Build in Django templates in the existing style |
| Hybrid desktop application | None in repo | Browser-based; "desktop" means the existing web UI. Nothing to build or break. Confirm if a separate desktop shell exists outside this repo. |
| Existing export services | Per-report openpyxl functions | Layer-local helper |
| Configurable approvals existing | None | New workflow mixin (5.4) |
| Reuse accounting for sales | Sales Invoice does not post | Follow `gc_posting` pattern (5.2) |
| IoT gateway | Tapo H100 hub, hatchery-setter only | Shed mapping table (5.5) |
| WhatsApp integration | Exists (templates, messages, per-register send) | Reuse in Phase 6 |

---

## 10. Phased implementation plan

Each phase ends with a written report (built, files touched, decisions,
regression result) and **stops for approval**. No phase is marked complete until
its tests pass. Nothing is committed or pushed without your say-so.

### Phase 1 — Foundation

- New `layer` app, registered in settings, urls, `MODULE_REGISTRY`, navbar and subnav.
- Masters: egg grade, collection round, production standard (versioned), feed
  specification (+ nutrients), feed schedule, expense category, vaccination
  schedule master, disease master (or picklist). Farm, shed, breed, bird
  category, feed/medicine/egg/packing items reuse existing masters.
- Flock master, chick receipt (against `ChicksPurchase`), placement, shed
  allocation, opening balance. Bird-population service with locking and the
  closing-birds formula.
- Workflow mixin and workflow permission table.
- Narration wiring, minting-based numbering, soft-cancel.
- Tests: population arithmetic, allocation limits against shed capacity, scoping,
  permissions, **broiler regression with a layer flock present**.

### Phase 2 — Rearing

Brooding and growing daily records, weekly weight and uniformity, mortality and
culling events, feed consumption (generating `StockIssue`), vaccination and
medicine (generating `StockIssue`, withdrawal-period tracking), lighting
programme, breed-standard comparison, transfer readiness. Shed-sensor mapping.

### Phase 3 — Egg production

Daily production with multiple collection rounds referencing one population row,
daily reconciliation, collection transfer, grading, quality inspection, packing
with configurable conversion, egg receipt (`StockReceive`), transfer, adjustment
and physical verification.

### Phase 4 — Commercial integration

Egg rate master, sales order, egg sale/dispatch/challan modelled on
`ChickSale`, return and credit note, customer receipt link, stock issue
generation, ledger posting behind `LayerPostingSettings` (enabled, cutoff).

### Phase 5 — Costing and reports

Cost ledger, allocation rules, daily/cumulative cost, cost per bird / egg /
dozen, flock P&L, closure and settlement; the 26 reports with branch / farm /
shed / flock / breed / date filters, Excel and print/PDF; dashboard.

### Phase 6 — Mobile, offline and AI

Mobile catalog entries and custom entry screens, offline queue integration,
GPS and photo, WhatsApp summaries, alert rules in `alerthub`, and an analytics
service layer (forecast, anomaly, decline) that only ever **writes
recommendations to its own table** and never to an operational document.

### Cross-cutting test gate (every phase)

Unit, API, migration forward/backward, permission and scoping, stock
reconciliation, population reconciliation, calculation tests with realistic
data (for example 20,000 birds housed, 0.05% weekly mortality, 92% hen-day at
peak), and the full existing suite for regression.

---

## 11. Decisions

**Resolved**

1. **Flock and batch relationship: fully separate module** (owner, 2026-11-25).
   The Layer app has its own farm, shed, breed and flock masters; nothing
   points at `BroilerFarm`, `BroilerFarmShed`, `BroilerBatch` or `DailyEntry`.
   This is option A and also settles decision 3 (no shared farm or shed
   master, so no company `Farmer` record and no leakage into broiler pickers).
2. **App and naming:** new app `layer`, default table names, `Layer` prefix.
   Built as proposed.
3. **Layer farms and sheds:** own tables (see 1).
4. **Workflow permissions:** Layer-owned permission table, closed by default.
   Built as proposed; the owner has not objected.

**Still open** (none blocks Phase 2)

5. **Accounting scope (Phase 4).** Which events post to the ledger on the
   `gc_posting` model (settings flag + cutoff date, cancel-and-repost).
   Proposed default: egg sale, spent-hen sale and flock closure only.
6. **Egg stock units (Phase 3).** One `Item` per grade with eggs as the base
   unit and tray/crate/carton as configurable conversions. Needs the grades
   and pack sizes actually in use.
7. **Sensors (Phase 2).** Is the Tapo H100 hub the only environment gateway for
   Layer sheds?
8. **Desktop.** The repository has no desktop application. Is there one
   outside this repo that needs checking?
9. **Migrations on deploy.** Confirm Layer migrations may ride the normal
   push-to-main deploy once a phase is approved.

---

## 12. Regression baseline and result

Full existing Python suite, run serially (`--parallel` does not work on this
Windows setup), against the code **before any Layer work** and again **with the
Layer app and its shared-file edits present**:

| Run | Tests | Failures | Errors |
|---|---|---|---|
| Baseline, before Layer | 3,028 | 2 | 3 |
| With Layer Phase 1 present | 3,108 | 2 | 3 |
| With Layer Phases 1-3 present (final) | 3,286 | 1 | 3 |

The five failing tests are **identical in both runs and all in the purchase
module**, so they predate this work and are not caused by it:

- `purchase.test_general_purchase_farm_batch.GeneralPurchaseFarmBatchTests`
  (4 tests: `test_a_farm_line_with_its_batch_saves`,
  `test_an_approved_change_without_the_batch_leaves_the_bill_untouched`,
  `test_warehouse_lines_need_no_batch`,
  `test_a_farm_line_without_its_batch_is_refused_and_nothing_saved`)
- `purchase.test_ledger_payment_rows.DisplayHelperGuardTests.test_no_view_asks_a_choiceless_field_for_its_display`

The 258 additional tests in the final run are Layer's. No test that passed before
now fails. In the final run 4 of the 5 baseline failures still occur (the four
`GeneralPurchaseFarmBatchTests`); `test_no_view_asks_a_choiceless_field_for_its_
display` passed that time. That one was not investigated and is not claimed as
fixed by this work - it may depend on test order or on other changes in the working
tree. Layer's phases 2 and 3 edited no shared file beyond the navbar block.

Migration state: `makemigrations --check` reports one pending change in
`alerthub` (0010, `AlertRule.rule_key` choices). Not caused by this work.

---

## 13. Not verified in Phase 0

- Whether the production database matches local data volumes. Local has 2
  farms, 4 sheds, 5 batches; production counts were not inspected.
- Suitability of the `picklist` app for Layer masters.
- Exact shape of `alerthub/catalog.py` rule entries (read the header only).
- Whether any report or dashboard widget already filters by shed type "layer"
  (23 `shed_type` references, only the model definition read in full).
- How `Warehouse` to ledger auto-creation behaves for many Layer stores.
- The mobile jest suite was counted, not run.
- Anything about a desktop shell, since none is in the repository.

---

## 14. Files changed in Phase 0

| File | Change |
|---|---|
| `LAYER_MODULE_PHASE0_AUDIT.md` | Added (this document) |

No existing file, table or setting was modified. The local test database
(`test_hitech_bims`) was created and dropped by the test runner during the
baseline run.
