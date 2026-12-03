# Layer module: UI and usability audit (Phase 1)

Audited 28-Nov-2026. **Nothing here is built.** It waits for approval of the findings and the design direction.

## 0. Summary

The module is complete and consistent in structure. Its weak points are in **data entry and reading figures**,
not in missing screens. In order of importance:

1. **Grade-wise forms are hard to use.** Egg Sale, Sales Order, Dispatch, Return, Grading, Transfer and Stock
   Verification place each grade box wherever the three-column grid drops it. On Egg Sale, one grade's eggs,
   rate and tax sit on different rows. On the phone it is one column of up to twenty boxes.
2. **Reports have two faults.** A filtered heading prints an internal number instead of a name, and the Print
   button prints only the first 25 rows.
3. **Registers hide data** under the pinned Action column, badly so on a narrow screen.
4. **Forms give no context** (stock available, birds, age) and no summary before saving.
5. **The same things look different** from page to page: numbers, dates, names, filters, empty states.

Most of the work is templates and styling. No database change is expected.

### What was checked

- Website with the **left sidebar** at 1366 and 390 pixels wide: 145 screens (dashboard, 37 lists including
  master registers, 38 add and value forms, 22 several-at-once forms, 22 record pages, 19 reports and the
  settings tabs; the first settings page was captured twice). All loaded, with no script errors. All desktop
  screenshots were looked at; of the narrow ones, a sample of 8 was looked at and all were measured.
- Phone app in the browser preview: 14 screens.
- A copy of the local database, with small demo data, signed in as an administrator.

### Not checked yet

A real phone; dark theme; edit and correction forms; error, loading and validation states (no form was
submitted); pages as a restricted user sees them; the phone's offline queue, several-at-once, dashboard and
attachment screens; speed with large data. With the **top menu**, only the header-button position was checked
(57 pages, before this audit).

## 1. Where the brief differs from the system

| Brief says | What is there | Proposal |
|---|---|---|
| Existing sidebar navigation | Yes. Each user chooses sidebar or top menu | Design for the sidebar, keep the top menu working |
| Existing React application | The website is Django pages; only the phone app is React Native | Keep Django pages. No rebuild |
| Farm Master: location, capacity, manager, unit, filters | All present, with map, photos and documents | Layout work only |
| Shed Master: equipment and sensor mapping, current flock, birds | All present on the shed page; bird counts come from the bird ledger | Layout work only |
| Access: groups left, permissions centre, access right, templates | Present | Add what is missing (section 6, Access) |
| Access: Compare Groups, Change History | Not built: left out by the owner earlier | The new brief asks for both, so both are proposed. **Please confirm** |
| Detail drawers, modal and tabbed forms | Drawers for Quick add on Farm and Shed and for permission templates | Keep full pages for entries. Drawers for small masters only. Collapsible sections rather than tabs, so required boxes are never hidden |

## 2. Faults found (fix these first)

These are errors rather than design choices. None changes a calculation.

**All nine were fixed on 28-Nov-2026.** The table below describes them as they were found.
How they were fixed, where it differs from the "Fix" column:

- F2: Print opens every row on one page, without the menus, and prints it. The totals sit above the table and
  at its foot on every page. The browser's own print command still prints one page and says so on the paper.
- F4: a register wider than its box gets narrower cells and wrapped words (dates, numbers and short codes are
  never broken). At 1366 and 1920 wide no register then hides a column, with either menu. The Action column
  is unpinned only below 576 wide; a narrow or zoomed window still keeps it in view.
- F5: server only. A record with its own summary now sends that and no second list of form values.
- F6: needs an app update. The same update carries a corrected question when deleting.
- F7: the panel names what the entry really changed. The edit warning no longer names bird ledger and stock.
- F9: report tables scroll sideways with the first column held. Cost columns were not regrouped.

| # | Where | Fault | Fix | Backend |
|---|---|---|---|---|
| F1 | Reports with farm, breed, customer or flock filters | The heading prints the internal ID: filtering by Sunrise Layer Farm shows **"Farm: 2"**. Seen on screen for farm; the same code pattern is used for the others, and the same text is passed to Excel and PDF | Print names | Yes: report heading text |
| F2 | All reports longer than 25 rows | The page holds 25 rows, so **Print** prints only those. Totals are the last row, so page 1 shows none | Print the full report; keep totals visible above the table | Yes: report page |
| F3 | Equipment register | Two columns are both headed **Status** (working condition, and Active) | Rename the first "Condition" | No (heading) |
| F4 | Registers | The pinned **Action** column covers data: on Bird Transfer the birds moved are hidden at 1366; Status or Attachments are cut off on others. At 390 wide only one or two columns can be seen | Fewer default columns, compact actions, no pinning on narrow screens | No |
| F5 | Phone record page | Values appear **twice** (seen on Daily Record: Flock, Shed, Dead and Mortality, Culled and Culling, water, temperature, humidity) | Send each value once | Server only, likely no app update |
| F6 | Phone bottom bar | **Daily Record** is highlighted while any other register or record is open (seen on Egg Sale and Egg Collection) | Highlight only for its own screens | App update |
| F7 | Delete panel on record pages | Always says "bird-ledger and stock effects are reversed", also on Customer Receipt and Flock Expense, which have neither. On a submitted entry, which posted nothing, it mentions reversing entries | Word it by what the entry really did | Template and a small view change |
| F8 | Flock Cost Ledger, Weekly Cost per Egg, Feed Plan vs Actual | The box reads "All flocks" but one flock must be chosen; the table then says "Nothing matches these filters" | "Choose a flock" | No |
| F9 | Flock Cost & Profitability | Sixteen columns are squeezed until amounts break across lines | Scroll sideways with the flock column fixed; group the cost columns | No |

## 3. Problems shared by many screens

| # | Existing | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|---|
| C1 | Sidebar, plus a strip of page tabs, plus breadcrumb | With the sidebar, the strip repeats the sidebar's menu. Master (15) and Reports (19) overflow and are cut off at both ends | Sidebar layout: a compact "page" switcher in place of the strip. Top menu: keep the strip, with a "More" list | Less clutter; no cut-off names | No |
| C2 | Filter card **and** a table search box. Farm and Shed use another filter style | Two searches; the filter card pushes data down, a whole screen on a phone | One filter bar, collapsed on narrow screens, one search | Data visible sooner | No |
| C3 | Totals cards only on Farm, Shed, Production Standard and Settings | Entry registers show no totals | Three or four totals per register for the filtered rows | Answers without opening a report | Yes: read-only totals |
| C4 | 20770 and 20,770; eggs as 61773.00; rates as 3.2000; dates as 2026-11-24 on the phone | Hard to read and compare | One number, money, egg and date format. Display only; stored precision unchanged | Faster, fewer misreadings | Display only (some server text) |
| C5 | The same technical sentence under every entry register; "Add and manage ... records" under masters | Says nothing about the page | One short page-specific line, or none | Less noise | No |
| C6 | "Layer Farm" in the menu, "Farm Master" on the page; "Weight Monitoring" and "Weight Record"; breadcrumbs differ on Farm and Shed | Same thing, different names | One name per screen everywhere | Easier to learn and support | No (labels) |
| C7 | One automatic three-column form for most entries | No grouping; order follows the database; the narration preview sits below the Save buttons; large attachment box before Save; no warning when leaving unsaved work | Shared form layout (section 5): header, lines, summary, attachments (collapsed), narration, actions in a bar that stays visible. Unsaved-changes warning | Faster, safer entry | Layout: no. Context and summary: see C8 |
| C8 | Forms show no stock, bird count, age or total | Mistakes appear only after Save | A read-only context strip and summary, **supplied by the existing server calculations** (never recalculated in the browser) | Fewer refused saves | Yes: read-only endpoints |
| C9 | Record page: one long label and value list; Cancel and Delete with reason boxes always open | Key figures are not prominent; red Delete draws the eye on every posted record | Key figures first, grade table for lines, Cancel and Delete behind a button that then asks for the reason. Same rights, same mandatory reason | Clearer; fewer slips | No |
| C10 | Empty Attachments column on registers | Uses width needed for figures | Paperclip with a count beside the actions | More room | No |
| C11 | Several empty-state texts; "- (not set)" | Inconsistent | One empty state with the next step | Clear | No |

## 4. Screen by screen

Every screen also gets C1, C2, C4, C6 and C7 or C9 where they apply. "Backend" means beyond templates and
styling. "Read-only" means showing figures the existing services already work out.

### Dashboard

| Screen | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|
| Layer Dashboard | Thirteen tiles of equal weight; apart from "Today", nothing is a link; "awaiting action" cannot be opened; farm table is cut off; text inside the use bars is unreadable; eggs shown as 61773.00 | Three groups: needs action (linked), today, flock and stock position. Wider tables | See and open what needs doing | No (links only) |

### Masters

| Screen | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|
| Unit | Large filter card for two rows; address and manager often blank | Compact register; farm count links to farms | Less space wasted | No |
| Farm: list, page, form | Active flocks column hidden at 1366; form is long with a large map before people and stores | Column priority; collapse map; Save always visible | Less scrolling | No |
| Shed: list, page, form | Filters wrap to two rows; some columns hidden | One filter row with "More filters" | Table starts higher | No |
| Breed: list, form | No sign of whether the breed has a standard or flocks | Add "Standard in force" and flock count | Spot gaps | Read-only |
| Production Standard: list, form | Recently improved (cards, ages, filter, icons) | Keep | | No |
| Production Standard: weekly values | Values typed as comma text in eight unlabelled positions | Keep paste; add an editable grid with column headings and row checks | Fewer wrong-column mistakes | No (same saved rows) |
| Vaccination Schedule | Age is shown in days only, while flock screens use weeks | Show weeks beside days | Easier to match to flock age | No |
| Shed Sensors | Empty register gives little guidance | Say what a sensor needs before it can be mapped | Self-explanatory | No |
| Collection Round | Fine; needs shared format only | Shared register | Consistency | No |
| Egg Grade | Weight band as "0.0 - 46.0" | "Up to 46 g", "46 to 53 g" | Readable | No |
| Egg Rate | Four decimals; every rate reads "Active", so the list does not show which one applies today | Mark the rate in force per grade and customer | Avoid quoting the wrong rate | Read-only |
| Pack Unit | Fine | Shared register | Consistency | No |
| Expense Category | "- (not set)" account on every row, no explanation | "Needed only when posting is on", with a warning when it is on | Clear | No |
| Flock Budget | Wide; status hidden | Group cost columns; total first | Readable | No |
| Feed Schedule | Overlaps and gaps in week ranges are not visible | Group by breed and show the week ranges in order | Spot gaps | No |
| Equipment | F3; needs repair does not stand out | Condition badge | Spot repairs | No |
| All master add forms | Short forms stretched across three columns | Two columns in a narrower card; related boxes together | Quicker | No |

### Flock and rearing

| Screen | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|
| Flock Master: list, form | Opening-balance boxes always shown | Show them only for an opening-balance flock | Shorter form | No |
| Flock page | No lifecycle at a glance; little shown for a planned flock | Stage line (planned, brooding, growing, laying, closed), opening and live birds, next due action | Understand a flock quickly | Read-only |
| Chick Receipt | Long form; file boxes and attachments are two separate upload areas | Sections: source, quantity and price (with net live birds and amount), documents | Fewer errors | Read-only summary |
| Placement | Birds left on the receipt and room in each shed are shown only inside the dropdown lists | After choosing, keep both in view beside the quantity | Prevent refusals | No (already supplied) |
| Daily Record: register, form, page | See the table below | Context strip and fuller register | One place to check the day | Read-only |
| Feed Consumption | No stock in store, birds in shed or planned grams while typing | Context strip: stock, birds, planned and actual g per bird | Catch wrong kilograms | Read-only |
| Weight Monitoring | Page is called "Weight Record"; no standard shown on entry | One name; show standard weight for the age | Judge the sample at once | Read-only |
| Vaccination and Medicine | Sixteen boxes in one block | Sections: what, how much, why, withdrawal; show "eggs held until" | Withdrawal is hard to miss | Read-only |
| Flock Expense | Fine; generic layout | Shared form | Consistency | No |
| Bird Transfer | Long note under "Into flock"; moved birds hidden in the register | From and To side by side with birds in each; note shown only when mixing | Safer moves | Read-only |
| Flock Closure | No summary of what is being closed | Show birds left and open entries before confirming | Informed closing | Read-only |

**Daily Record: the brief's list**

| Item | On the form now | On the record page now | Proposed |
|---|---|---|---|
| Flock, shed | Yes | Yes (farm shown with the shed) | Keep, name the farm |
| Age | No | No | Context strip |
| Opening birds, closing birds | Only a bird count in the shed list | Yes | Context strip, closing preview from the server |
| Mortality, culling | Yes | Yes | Keep, largest boxes |
| Transfers | No | No | Show the day's moves, read-only |
| Feed consumption | Separate entry | No | Show that day's feed entries, read-only, with a link. Do not enter feed twice |
| Water, temperature, humidity, remarks | Yes | Yes | Keep |

### Egg production

| Screen | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|
| Egg Collection | Nine egg counts in one block, no running total; register has no totals | Two groups (for grading, wasted) with totals and % wasted | Check counts against the tray | Read-only summary |
| Egg Grading | Grades scattered; ungraded stock not shown; no used = graded + wasted check | Grade table with weight bands and a live balance line | Reconcile before saving | Read-only |
| Egg Inspection | Defect result known only after saving | Show defect % against the limit | Immediate result | Read-only |
| Egg Packing | No stock available; packs not converted to eggs | "3 crates = 1,080 eggs; 27,128 in stock" | Prevent over-packing | Read-only |
| Egg Transfer | Grades scattered; no stock per grade | Grade table with stock at the sending farm | Prevent refusals | Read-only |
| Stock Verification | Boxes labelled with item codes; book stock not shown on entry | Table: item, books, counted, difference. **Confirm whether counters should see book stock** | Clear count sheet | Read-only |
| Path from collection to stock | Nowhere shown | A short flow line on each egg page: collection, grading, packing, stock | Newcomers follow it | No |

### Sales

| Screen | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|
| Egg Sale form | The main problem (C7, grades scattered); no totals; no customer balance or stock | Grade table: eggs, rate (rate in force shown), tax %, amount; returned and lost only when billing a dispatch; totals with freight | Fast, checkable billing | Read-only totals and rates from the server |
| Sales Order | Grades scattered; no value total | Grade table with total | Same | Read-only |
| Egg Dispatch | Grades scattered; order pending quantity not shown | Grade table: ordered, supplied, pending, sending, in stock | No over-supply by mistake | Read-only |
| Sales Order page | Good table of ordered, supplied, pending; sits below attachments | Move it to the top | Key answer first | No |
| Egg Dispatch page | "Make the bill" and the challan sit below attachments | Put them in the header | Next step is obvious | No |
| Egg Sale Return | Sold and already returned quantities not shown | Grade table: sold, returned before, returning, credit | Prevent refusals | Read-only |
| Customer Receipt | Outstanding not shown. **Allocation against bills does not exist** | Show the Layer outstanding figure. Allocation would be new business logic, so it is **not** proposed | Know what is due | Read-only |
| Spent Hen Sale | Amount not shown while typing; birds in shed not shown | Context and amount summary | Fewer errors | Read-only |
| Delivery challans | Not reviewed visually | Review at implementation | | No |

### Reports (19)

Shared by all: filters have **no visible labels** (two blank date boxes), no Unit or Shed filter, no search or
sorting, no totals above the table, and the heading shows blanks such as "From: - To: -". Excel, PDF and Print
exist. F1 and F2 apply.

| Report | Also | Proposed | Backend |
|---|---|---|---|
| Flock Register | | Labelled filters, search, sort | Yes (shared report page) |
| Placement | | Total birds on top | Yes (shared) |
| Bird Population | Date shown as 2026-11-28 | Totals by farm; one date format | Yes (text) |
| Mortality and Culling | Long list, total on the last page | Dead, culled and % on top; group by flock | Yes |
| Feed Consumption | Same; plan differences not highlighted | Totals on top; highlight beyond a stated tolerance (**agree the tolerance first**) | Yes |
| Weight vs Standard | Flag column empty and unexplained | Say what raises a flag | No |
| Vaccinations Due | | Overdue first, coloured | No |
| Egg Production (Hen-Day) | | Eggs and average hen-day on top, using the report's own calculation | Yes |
| Egg Grading | Total only at the foot | Totals and grade mix on top | Yes |
| Egg Stock | Eggs as 5212.00 | Whole eggs | Display |
| Egg Breakage and Wastage | Long | Totals and % on top | Yes |
| Daily Flock Reconciliation | Column "In" shows **-3000** for birds moved out | Rename "Moved (in or out)", or split | Heading: no |
| Layer Sales Register | | Eggs, hens, returns and net on top | Yes |
| Layer Customer Outstanding | "As of: today" | Show the date; total on top | Yes (text) |
| Flock Cost Ledger | F8 | Ask for a flock first | No |
| Flock Cost and Profitability | F9; a long paragraph of method above the table | Method in a collapsible note | No |
| Weekly Cost per Egg | F8 | Same | No |
| Budget vs Actual | Over or under shown only as a signed number | Colour and words | No |
| Feed Plan vs Actual | F8 | Same | No |

**Unit and Shed filters** need report code changes. On cost and profit reports a filter may only choose which
flocks are listed. It must **never split a flock's cost** between farms or sheds (excluded). A Shed filter is
not proposed there.

### Access control and settings

| Screen | Problem | Proposed | Benefit | Backend |
|---|---|---|---|---|
| Group Permissions | Three panels already work. The page is very long and Save scrolls away; no unsaved marker; no "clear all" | Panels scroll on their own; Save bar stays; unsaved marker and leave warning; select and clear for all | No lost work | No |
| Compare Groups (new) | Not available | Two or three groups side by side, differences only | Check roles | Read-only; no table expected |
| Change History (new) | Not available | List who changed a group's rights and when | Accountability | Read-only. The ERP's audit log already records these models. **Check first that every way of saving is recorded**; bulk saves can bypass it |
| Approval Steps | 21 rows of three unlabelled-column ticks, far from the group rights | Table with column headings, column ticks, one line on who can do each step | Less error-prone | No |
| Stock and Egg Accounts | Fine | Mark which are required and which are missing | Setup checklist | No |
| Ledger Posting | Dense; both switches are off by default | Show clearly that posting is OFF; keep the accountant warning | No accidental switch-on | No |
| WhatsApp Summary | Shows a developer command name (seed_layer_whatsapp_template) | Plain instruction | Users are not asked to run code | No |

Rights, mandatory reasons, automatic reversal and the refusals when later stock use depends on an entry all
stay exactly as they are.

### Several-at-once forms (22)

Wide grids hide boxes (up to about 1,000 pixels off screen on Vaccination and Medicine), and Flock and Shed
scroll away. Proposed: fix the first columns, show a row count and totals, keep the buttons visible, and move
rarely used columns into a per-row "more". At 390 wide, one card per row. No backend change.

### Phone app

The hub and section grid are clear, and statuses read well. Do not change the server-driven approach.

| Screen | Problem | Proposed | Backend / app |
|---|---|---|---|
| Layer home | Three figures, nothing needing action | Add "needs action" from the server | Server; app only if a new block type is needed |
| Registers | Rows show number, date and place; no key figure; names are cut off | Server sends one key figure per row (birds, eggs, amount) | Check what the app can already draw |
| Record page | F5; ISO date | Once each, one date format, key figures first | Server |
| Bottom bar | F6 | Fix highlight | App update |
| Egg Sale form | About twenty grade boxes in one column; "returned" and "broken or lost" appear with no dispatch chosen (the website hides them) | Group by grade, open one grade at a time; show return boxes only when billing a dispatch | Server description **and** app support (update) |
| Other forms | No context; location warning takes space | Same context strip as the website, from the server | Server; app update if new |
| Reports | One tall card per row; no totals; tile names cut off | Totals first, compact rows | Server and app |
| Sync status | An Online chip is shown | Review the offline and pending screens on a real phone before changing | Not assessed |

An older installed app ignores new server features, so anything needing app support must still work without it.

## 5. Existing and proposed layouts

**Grade entry (Egg Sale)**

```
EXISTING                                   PROPOSED
Date        Farm         Customer          Egg Sale  LES-new                      [Draft]
Dispatch    Order        S eggs            Date  Farm  Customer  Dispatch  Order
S rate      S tax        M eggs            In stock - S 5,212  M 20,063  L 27,128
M rate      M tax        L eggs            Grade   Eggs   Rate    Tax %   Amount
L rate      L tax        XL eggs           S      [    ]  [3.20]  [  ]       -
XL rate     XL tax       Freight type      M      [    ]  [5.10]  [  ]       -
Freight     Vehicle      Driver            L      [    ]  [5.80]  [  ]       -
Remarks                                    Total      -                        -
Attachments                                > Freight and vehicle   > Attachments   > Remarks
[Save] [Save & post]                       Narration: ...
Narration                                  [Save] [Save & post] [Cancel]     (stays visible)
```

**Register**

```
EXISTING                                   PROPOSED
page tabs (cut off)                        Title                                    [+ Add]
Title, long sentence           [+ Add]     [cards: totals for the rows shown]
[filter card + Submit]                     [From][To][Flock][Status]  [search]  [More]
[table tools + second search]              table: key columns, then compact actions
table, columns hidden under Action
```

**Entry context (Daily Record)**

```
F-2025-OB  Layer House 1, Sunrise  |  Age 89 weeks  |  Opening 7,979  |  Moved 0  |  Feed today 877 kg
Dead [   ]   Culled [   ]                         Closing: from the server preview
Water [   ]  Min [  ] Max [  ] Humidity [  ] Light [  ]
> Supervisor, remarks, attachments                                  [Save] [Save & post]
```

(Figures in the layouts are examples.)

**Record page:** header (number, status, next action) → key figures → lines → effects (stock, ledger) →
attachments → history. Cancel and Delete open from the header and then ask for the reason.

**Report:** title → labelled filters → totals → table (sort, search, fixed headings) → Excel, PDF, full print.

## 6. Design system

- Use the ERP's existing colours, cards, buttons and Select2 boxes. No new framework.
- Shared parts, built once: page header, filter bar, totals cards, register, grade table, context strip,
  form action bar, record header, report page, empty state.
- Numbers: Indian or western grouping as the rest of the ERP does (confirm), whole eggs and birds, money to two
  places, rates as entered without trailing zeros. Dates as 24-Nov-2026 everywhere.
- Icons always with a hover name. Destructive actions are never the most prominent control.
- Static file changes need collectstatic and a version stamp; template-only changes do not.
- Any total or preview shown while typing comes from the server's own calculation.

## 7. Business rules kept

Posted entries stay editable and deletable by authorised users, with a reason, history and automatic
reversal, and the existing refusals. Accounting and cost posting stay optional and off; flock closure is not
posted. Stock stays in the main Inventory. The six excluded features are not introduced. Other modules are not
touched; any change to shared files would be asked about first.

## 8. Order of work (each step tested before the next)

1. **Faults F1 to F9.** Small, and F1 and F2 affect reports people may print.
2. **Shared parts:** numbers and dates, register, filter bar, form action bar, record page.
3. **Grade table** on the seven grade screens, with server totals.
4. Masters, then flock and rearing (Daily Record first), then egg screens, then sales.
5. Reports, including Unit and Shed filters.
6. Access page, Compare Groups, Change History.
7. Phone, grouping what needs an app update into one update.

**Progress, 29-Nov-2026** (design approved by the owner; committed up to the grade-row figures, not pushed):

- Step 1, done: the nine faults. Step 4 and later: not started.
- Step 2, partly: the shared entry form (`layer_form.html`) keeps the Save buttons in view, folds Attachments
  away when empty, puts the narration above the buttons, says at the top when a save was refused and warns before
  unsaved work is left. Registers were refitted (narrow Action column, a plain dividing line, shadow only when
  something is underneath). Not yet: number and date formats, one filter bar, totals cards, record page,
  empty states, the compact page switcher.
- Step 3, layout done: grade and item boxes stand one row each on the six grade forms and Stock Verification
  (`StyledForm.grid()`, `_layer_grade_grid.html`).
- Step 3, figures done: while typing, the server sends stock, what is left on an order or a sale, the rate in
  force (as the empty rate box's hint), amounts and totals (`layer/services/figures.py`, in the narration
  preview's answer). Each uses the code saving or posting uses; the posting's stock check is now
  `stock.available()`. Shown only to those who may add or edit. As before, the preview also needs the Layer
  Dashboard view right. Stock Verification shows no book stock (decision 6 is open). The phone app has no
  figures yet.
- Step 2, numbers done: Indian grouping on Layer screens, record summaries, entry figures, PDFs, the daily
  summary and the phone's dashboard, flock and record pages (`layer/formats.py`, `layer_format` filters).
  Eggs and birds are whole, money has two places, rates and weighed quantities lose trailing zeros. The
  registers' Copy, CSV and Excel send plain numbers, and a report's Excel file holds every formatted figure
  as a number (`formats.Figure`). Percentages and dates in it were still text; done 2026-12-02 in
  `exports._typed`: a cell that is exactly a printed percentage ("12.5%", "+3.25%") or date ("10-Mar-2026")
  goes in as the number or date and shows the same text (anything that only resembles one stays text).
- Download faults in Layer's own export code, found on 29-Nov-2026 and fixed: text starting with "=" was
  saved as a formula in report Excel files (and sent unguarded by the registers' Copy and CSV); a "<" in
  a name or remark stopped a PDF download or changed how it looked; a control character in pasted text
  stopped an Excel download. Tests: `layer/tests/test_export_safety.py`. Exports of other ERP modules were
  not checked.
  Unchanged: stored values, narrations, error messages, the numbers in the phone's report rows, and dates
  the phone gets as 2026-11-24.
- Step 2, record page done (web): key figures as cards, grade and counted-item lines as a table, related
  entries before the stock effects, files after. The next step, Cancel entry, Return to draft and Delete
  are in the header; the last three open a question that asks for the reason (same rights, same required
  reason). Arrangement is in `layer/record_page.py`; the PDF and the phone take the same rows as before.
  Seen at 1024 and 1366 wide: the ERP's shared top bar is wider than the window there (sidebar 1024 by
  166 px, top menu 1366 by 9 px) on every page; it is not Layer's and was not changed.
- Step 2, entry registers done (the lists of the 21 record types): totals cards, one compact row of
  filters (behind a Filters button on a narrow screen), an empty message that says what to do, and the
  long sentence under the title removed. Totals (`layer/register_totals.py`) are database sums over every
  entry the filters match, of one status: the one chosen, otherwise Posted. The table's own search does
  not change them, and the page says so. The Number box shows only when the list is longer than the rows
  sent, or a number search is already set; otherwise the table's search is the only search.
  The Attachments column stays (C10 not applied): the owner earlier asked for it as other modules have it.
  Still open in step 2: the same for master lists (Flock, Farm, Shed and others), and the compact page
  switcher.
- Dashboard done (web): three groups (Needs action, the day, flocks and stock); a card links to the page
  that shows the same thing, only for a user who may open it, and for a past day only where that page can
  show that day. New status filter "Awaiting action" (Submitted, Verified, Approved) so the waiting
  lists match their cards. Waiting counts still cover chick receipts and placements only. Flocks on egg
  withdrawal has no page to link to. Tables take the full width; on a phone they keep name and birds on
  screen. The phone app's dashboard is unchanged. Arrangement: `layer/dashboard_page.py`.
- Daily Record context done (web): the entry form shows age, opening birds, the day's other bird changes,
  closing birds after the entry and the day's feed entries (links, for users who may see feed), and warns about
  too many birds or a second entry for the day. The record page shows age, changes, feed and, before posting,
  the closing it will leave. All figures come from the server (`layer/services/day_context.py`). Also fixed: previews now follow changes made by page scripts (a shed
  list refilled for another flock). The phone app is unchanged.
- Fault fixed (found while building the Daily Record register): a flock with no hatch date went on counting its
  age from a placement that had since been cancelled, deleted or moved to a later date, because the bird ledger
  keeps the old line beside its reversal. Age, and which vaccinations are asked for, now follow the placements
  that still stand. Owner's decision: age does not take the hatch date typed on a Chick Receipt.
- Daily Record register done (web): age, opening birds, the day's other bird changes, closing birds (posted
  entries only, else a dash) and posted feed (users who may see feed); a posted row adds up across. Water,
  temperature and humidity start hidden under Column visibility, and are in the exports. Worked out in a few
  queries whatever the length. For every entry register on a narrow table, the Attachments heading becomes a
  clip and the row buttons stand at least two to a line. At 1024 wide with the side menu, this register still
  scrolls sideways. The phone's list is unchanged.
- Reports, first part done (web): filters have names and a Clear button; headings read as sentences with
  dates as 28-Nov-2026 and no empty blanks (the same line goes to Excel, PDF and the phone); totals stand as
  cards, with eggs sold, returned, spent hens and net on the Sales Register and birds by farm on Bird
  Population; the method behind the weight flag, weekly cost and profitability is folded away on screen;
  the reconciliation's "In" column is now "Other changes". Fault fixed: a wrong date in the address made
  reports and entry lists fail; it is now left out of the filter. Still to do (search and sorting came later, below): Unit and
  Shed filters (never splitting a flock's cost), grouping by flock, the percentages on mortality, wastage and
  hen-day, colour on Vaccinations Due and Budget, and the feed tolerance once agreed.
- Group Permissions, first part done (web): a Save bar stays in view and says whether anything is unsaved (a tick
  put back is no change); leaving with unsaved ticks asks first; on a wide screen the permissions scroll in
  their own panel with the column names held; Tick all and Clear all act on the screens the section and search
  list, never on approval rights.
- User Permissions tab done (web), at the owner's request: per-person screen ticks, approval rights and farm
  limits, each switched on separately and applying to Layer only (see LAYER_MODULE.md 5c). Database update 0029.
  Two small additions to the shared User and phone permission code let Layer answer for its own screens.
- Report search and sorting done (web): up to 1,000 rows are sent together, with a search box and sortable
  headings (dates and Indian-grouped figures sort as such); the totals row stands in the table's foot so sorting
  never moves it. Search changes only the screen: totals, Excel, PDF and Print cover every row the filters
  match, and the page says so. Longer reports keep to pages and say why. Phone unchanged.
- Checked against the newer shared button-hiding script on main: Layer's Verify, Approve and Post stay for an
  approver with View alone, and Settings saves stay for View and Edit.
- Fault fixed (found while building the Unit and Shed filters): someone limited to a farm or unit (not to sheds)
  saw the other farm's part of a flock split between farms: in hen-day, the daily reconciliation, the flock
  page's shed-by-shed rows and the phone's Live Birds. A Farm filter also left hen-day counting the whole
  flock beside one farm's eggs. Shed-by-shed figures now cover the sheds in view.
- Unit and Shed filters done (web and phone, the phone drawing them from the server): Unit on 15 reports,
  Shed on 8 shed-wise ones. On profitability and budget, Unit (and Farm) only choose which flocks are listed;
  a flock's figures stay whole. No place filter on Customer Outstanding (a receipt need not be taken at the
  farm that sold) or on the one-flock cost reports. Egg stock by unit counts a store shared with another unit
  whole, and says so. Still to do on reports: grouping by flock, the percentages on mortality, wastage and
  hen-day, colour on Vaccinations Due and Budget, and the feed tolerance once agreed.
- Report figures done: Vaccinations Due counted and coloured; Budget says over or under budget beside each
  figure, only spending past the budget as a warning (screen only; exports unchanged); Egg Production shows
  the average hen-day (all eggs over the bird-days of the rows), Breakage the share of every egg laid, Egg
  Grading each grade's share of graded eggs and waste of eggs used; Mortality totals each flock when several.
  Fault fixed: the report's "Dead %" and the record's "Mortality % of opening" count culled birds too, and
  now say so (the figure is unchanged). Waiting for the owner: the base for a period's mortality %, and the
  feed warning tolerance.
- Feed Consumption context done (web): while typing, the form shows age, birds in the shed, grams per bird for
  the entry and for the day, other feed recorded that day (links), the breed standard and how far the day is
  from it (no warning colour until a tolerance is agreed), the feeding schedule (a different feed is pointed
  out, without alarm) and what the farm's feed store can issue, in red with the reason exactly when posting
  would refuse. All from the server (`layer/services/day_context.py`). The phone is unchanged.
- Weight Monitoring done (web): the page has the menu's name; while typing it shows age, birds, the standard
  weight for the age, how far the sample is from it (red by the Weight vs Standard report's own tolerance),
  the uniformity needed to move, the last weighing and the gain since, and warns of a second entry for the day.
  The approval-steps setting still says "Weight Record".
- Flock Closure done (web): before saving it shows age, birds housed, dead, culled, birds still on the books
  by shed (sheds outside a user's access as a number only), entries not posted with links, which of them
  closing would leave unable to be posted (all but flock expenses), and whether it can be closed with this
  date, by the same two rules posting applies. Phone unchanged.
- Bird Transfer done (web): while typing, the sending and receiving sheds stand side by side, before and
  after, with capacity, room and arrivals after deaths on the way; it warns exactly where posting would refuse
  (birds, capacity). Mixing is explained only when another flock is chosen; the box's help is now one line (the
  phone's question before saving still gives the full warning).
- Vaccination and Medicine done (web and phone form order): four parts (what was given, how much, why and by
  whom, egg withdrawal); the form shows birds, what the store can issue in the item's stock unit, until when
  this entry holds the eggs and any longer hold already standing.
- Flock page done (web): a stage line (Planned, Brooding, Growing, Laying, Closed, by the same rule as before)
  and the next thing to do, with a link only for someone who may add it.
- Chick Receipt and Placement done (web): the Chick Receipt form shows live birds after the dead on arrival,
  the amount and cost per live bird, the chicks' age on arrival, what is already placed and any earlier receipts
  of the flock. The Placement form shows the receipt beside the shed, before and after, and warns exactly where
  it would be refused (more than the receipt has left, more than the shed holds, a closed flock). Both keep the
  typed narration box; the figures use the same preview address, which now serves these two forms as well.
- Flock form done (web): the opening-balance eggs box shows only while "Birds already on the farm" is ticked, and
  the hatch date is marked required then. Unticking puts the eggs box back to 0 so nothing typed there can be
  refused out of sight. A saved opening-balance flock, whose tick is locked, still shows its eggs. What the
  server accepts and refuses is unchanged.
- Egg Collection, Egg Inspection and Egg Packing done (web): Collection has two headed parts (for grading,
  wasted) under a strip with the birds that could lay, the round's totals, the wasted share, other rounds that day
  and eggs per 100 birds; it warns exactly where posting would refuse (more eggs in a day than birds, no ungraded
  egg item, no egg store) and points to a round already entered. Inspection shows the defect rate, the limit and
  pass or fail as the saved entry will judge it. Packing shows eggs in the packs (for example 5 x 360 = 1,800),
  what the store holds loose and what is left, and the packing material in store. Stock Verification waits for the
  decision on showing book stock to counters.
- Master lists, first part done (web): the generic master lists (Unit, Breed, Collection Round, Egg Grade, Pack
  Unit, Vaccination Schedule, Shed Sensor, Egg Rate, Expense Category, Flock Budget, Feed Schedule, Equipment)
  and Flock Master now show totals in the look of the Farm and Shed masters (records, active, inactive; Flock:
  by status and live birds), counted within the filters. Equipment that needs repair is counted in red and its
  condition is a red badge. Flock Master's live birds are grouped like the tile. Not yet: Expense Category's
  account explanation, Feed Schedule week ranges grouped by breed, Flock Budget cost columns grouped.
- Owner's decisions of 2026-12-02 ("do as per needful / recommended") built:
  - Feed tolerance 10% either way (`FEED_TOLERANCE_PCT` in services/standards.py). The Feed form shows the day
    against the standard in red with a note when past it; the Feed Consumption and Feed Plan vs Actual reports
    put "more than 10% above / below" under the figure, on screen only (exports and the phone unchanged).
  - Stock Verification: no books while counting (the entry form never showed them); the saved page shows a dash,
    not a false zero, for books and difference until the count is posted.
  - Mortality report: a new total, "Dead + culled % of birds at start", over the birds in each flock and shed
    before its first row plus the birds that arrived by its last (`rearing.period_loss_base`). Each row's own %
    is still of that day's opening birds; nothing existing was changed.
- Master extras done (web): Expense Category says the expense account is needed only while ledger posting is on,
  and with posting on names the categories that would stop an expense posting (red badge). Feed Schedule lists
  by breed in week order and notes gaps (plain) and lines of one breed that share a week (warning); all-breeds
  lines fill a breed's gaps and never clash with its own (`layer/services/schedule_check.py`). Flock Budget puts
  Total cost straight after the flock, then Chicks, Feed, Medicine, Other. No figure changed.
- Egg flow line done (web): Egg Collection, Egg Grading, Egg Packing and Egg Stock pages (list, form, detail,
  report) show Collection > Grading > Packing > Stock with the current step marked and the others linked, for
  the steps the user may open (`layer.ui.egg_flow`, `_layer_egg_flow.html`). Inspection is a check beside the
  flow and has no line. Hidden when printing; hints are dropped on a phone.
- Page switcher done (web): with the side rail, a Layer section's pages are one dropdown (current page named,
  every page the user may open listed, "N pages in this section"), not a strip repeating the rail. The top bar
  keeps its wrapping strip. The rail's own section click opens its flyout as on any page without a strip.
- Compare Groups and Change History done (web, read-only), two new tabs on Layer > Settings > Access & Workflow
  (`layer/services/group_tools.py`). Compare: two or three groups, only the rows where they differ (screen
  rights, approval and posted-entry rights, unit/farm/shed reach), with the count that agree; a group with
  nothing saved and an administrator group are named as having everything. Change History: the latest 150 saves
  of Layer rights read from the audit log, one entry per save per group or person, searchable by name.
  Audit check, as the audit asked: every save path for group rights (the Layer page and the ERP's User Access
  Groups screen) saves a row at a time and is logged. **Fault found and fixed:** a person's own Layer rights
  were inserted in bulk, which the log never hears of, so removals were logged but additions were not; they are
  now saved a row at a time. Limit that remains: the log records a new row without its contents, so the rights
  a row started with are not shown (later changes and what it held when removed are).
- Setup pages done (web, words only; nothing saved or posted differently, `layer/services/setup_check.py`).
  Approval Steps is a table with column headings (Document, Verification, Approval, Different person) and a
  last column naming the groups that can take each required step, "no group yet" in red when only an
  administrator can. Stock and Egg Accounts marks each setting Set or Needed - not set, with a strip on top
  listing what is still to set; the packing account is grey "only when packing uses material". Ledger Posting
  opens with two plain banners, sales posting and cost posting, each OFF or ON (with its start date and how many
  accounts are still to set); an empty account is marked Needed only while its own switch is on, and is not
  marked while off. The accountant warning is kept as it was.
  WhatsApp Summary no longer tells people to run a developer command: it says in words that WhatsApp must
  approve a template, shows "Template ready: <name>" (or "No template yet", or "switched off") from the ERP's
  own WhatsApp Templates list, and where to add one. The command itself is unchanged and still works.
- Several-at-once forms done (web, all 22 share one screen; no backend or saving change): on a screen 768 wide
  or more the first one or two picker columns (flock, shed) stay pinned beside the row number while the other
  boxes scroll; every row is numbered; a bar with Add row, Save and Cancel stays at the foot of the window with
  "N of M rows filled in" (a row counts when something differs from its starting values, as the server judges
  it); and counts and amounts that add up are totalled under the table as they are typed: Dead and Culled, feed
  kg, each egg grade, packs, birds on a placement or transfer, expense and receipt amounts, shed capacity and
  flock budget parts (`multi.TOTAL_COLUMNS`). A column whose unit changes row to row (a medicine's quantity,
  packing material) is never totalled. On a phone each row is a card with every box headed by its name, and
  the totals show as one line. Not done: a per-row "more" for rarely used columns (the cards and pinned
  columns already reach every box; it would hide boxes people fill in).
- Phone app figures, first part done (server and a small app change; an older app works unchanged):
  every register row now carries `figure` (`layer.api.KEY_FIGURE`: birds on a placement, dead on a daily record,
  kg of feed, eggs, an amount on a sale, receipt or expense), taken from the register's own column, so it is the
  number the website's table shows; the app draws it above the status badge when it is sent, and an app that
  does not know it ignores it. The home's headline figures gain "Awaiting Action" (entries submitted, verified
  or approved but not posted, in the registers the user may open and within their access), shown only when
  there is something waiting, and drawn by any installed app because it is an ordinary headline figure. Needs
  the next JS update to show the row figure (see mobile/OTA.md).
- Phone app figures, second part done (same rule: older apps work unchanged): the record page leads with the
  key figure and shows the Trail in the one date style (10-Mar-2026 14:05); the report data now carries
  `totals`, the same figures the website leads with (`views._totals_of`), and the app draws them first in a
  card and does not repeat the closing Total row at the foot. `rows` is unchanged, so an older app still shows
  the closing row as before.
- Phone app figures, third part done (needs the next JS update to show; an older app shows the form as before):
  the Egg Sale form describes each grade's boxes with `group` ("Grade S") and the returned and lost boxes with
  `only_with` ("dispatch"), set in `LayerEggSaleForm`; `describe_form` sends them as optional hints. The app
  (`mobile/src/layer/groups.ts`) draws a tappable heading per grade, opened by hand or when something is typed
  in it (a saved sale or a dispatch's prefill opens), counts the boxes filled on the heading, and draws the
  return and loss boxes only once a dispatch is chosen. No other form sends hints. The bottom bar highlight (F6)
  was already fixed in 69028e8 (`mobile/src/layer/tabs.ts`).
- Phone app figures, fourth part done (needs the next JS update to show; an older app is unaffected): the entry
  forms that carry a context strip on the website (Daily Record, Feed, Weight, Closure, Transfer, Health,
  Receipt, Placement, Egg Collection, Inspection, Packing; `views.CONTEXT_BUILDERS`) now show it on the phone
  too. The manifest marks them `context`, and `POST layer/docs/<key>/context` (optional `?pk=` when correcting)
  answers from the same code as the website (`views.preview_answer`), using the phone's own rights. The app asks
  700 ms after typing stops and keeps the last answer when there is no signal. Nothing is saved.
  Not assessed: Sync status (needs a real phone).
- Checked in a browser on 2-Dec-2026 (a copy of the local database; light and dark theme; 1366 wide): an empty
  Daily Record save (the "Not saved" banner and the two missing boxes marked), the correction form of a posted
  record (reason box, the day's figures, narration, "Save correction"), a record page, a register, the
  Mortality report and the Dashboard. No script errors, and the dark theme reads cleanly. Still not checked:
  pages as a restricted user sees them and a real phone.
- Speed with many records, first check (2-Dec-2026, `layer/tests/test_query_counts.py`): a page must not ask the
  database more questions for each extra row. The website's Daily Record, Mortality, Flock Register, Egg
  Collection and Egg Sale pages already passed. Found and fixed: the phone's Daily Record list and both the
  website's and the phone's Feed Consumption list asked the bird ledger once per row (about one query per
  row, 57 for a page of 25 feed records); each page now works the birds out for all its rows in one query
  (`day_context.warm_birds`), giving the same figures. Other registers are not yet covered by the test.

## 9. Decisions needed

1. Approve this design direction?
2. Do step 1 (faults) first, on its own? *Recommended.*
3. Sidebar layout: replace the strip of page tabs with a compact switcher? *Recommended. Built 2026-12-02.*
4. Keep full pages for entries, with drawers for small masters only? *Recommended.*
5. Confirm Compare Groups and Change History, which were left out before. *Recommended. Built 2026-12-02.*
6. Stock Verification: should the person counting see book stock? *Decided 2026-12-02: no, not while counting.*
7. Feed report: what difference from plan should be highlighted? *Decided 2026-12-02: more than 10% either way.*
8. Number grouping: Indian (1,00,000) or western (100,000)? *Taken as Indian, as the ERP's amounts already
   are; one function changes it.*

## 10. Brief's deliverables

| Deliverable | State |
|---|---|
| 1 Audit report, 2 improvement list | This document |
| 3 Existing and proposed layouts | Main patterns in section 5; per-screen drawings with each step |
| 4 Design system | Direction in section 6; completed with step 2 |
| 5 to 11 Screens, components, validation, tests, file list, open issues | After approval |
