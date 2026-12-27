"""Mobile Access — what each group may open and do in the phone app.

The mobile client asks ``/api/v1/auth/permissions`` what it is allowed to show
and gates its home hub on the answer. Until this page existed that answer was
computed purely from the web tab matrix; it then became a second switch that
could only narrow it (web matrix AND Mobile Access).

It now stands on its own. Once a group has been set up on the Mobile Access page,
its ticks alone decide what its members may do from the phone, in either direction:
a screen can be given on the phone without the web, or kept off the phone with the
web. The web matrix still answers for a group that has not been set up (so nothing
changes until someone does), for a screen the phone has no row for, and for an
action this page does not govern (print, WhatsApp...). Somebody on personal
permissions stays held to those as well.  ``phone_verdict`` is the one place that
says so, and ``user.access.user_can`` asks it for every request from the phone.

Keys match ``MODULE_NAV`` in ``mobile/src/api/permissions.ts`` — the phone's
module keys — and each maps to the nav group of the same name in
``user.access.MODULE_REGISTRY`` (SMS is the one that differs: the phone calls it
``sms``, the registry calls it ``notifications``).
"""
from __future__ import annotations

import functools

#: ``(key, title, nav, icon, colour)`` for every module the phone can show.
#:
#: ``key``    — the mobile module key (matches MODULE_NAV in the RN app)
#: ``nav``    — the nav group in user.access.MODULE_REGISTRY that gates it
#: ``icon``   — Font Awesome class for the editor/preview
#: ``colour`` — the module's accent **from the phone app** (ACCENTS in
#:              mobile/src/theme/tokens.ts). Taken from there rather than
#:              chosen here: this page describes the phone, and showing
#:              Broiler green while the app shows it orange is exactly how
#:              one product starts feeling like two.
#: Listed in the order of the ERP's menu.
MOBILE_MODULES = [
    ("broiler",   "Broiler",    "broiler",       "fa-solid fa-kiwi-bird",     "#ea580c"),
    ("hatchery",  "Hatchery",   "hatchery",      "fa-solid fa-egg",           "#4338ca"),
    # Layer sits after Hatchery, as on the web. Its screens are described by the server
    # (layer/api.py manifest), so they are deliberately NOT in PHONE_SCREENS: that list is
    # mirrored into the app's code, and a screen listed there would need an app rebuild every
    # time Layer changes. The module switch is the phone-side control; its screens also get rows
    # on the Mobile Access page, read from the server's manifest sources (layer.api.phone_tabs),
    # and the web matrix still governs each tab.
    ("layer",     "Layer",      "layer",         "fa-solid fa-egg",           "#ca8a04"),
    ("purchase",  "Purchase",   "purchase",      "fa-solid fa-truck",         "#f59e0b"),
    ("sales",     "Sales",      "sales",         "fa-solid fa-cart-shopping", "#16a34a"),
    ("account",   "Account",    "account",       "fa-solid fa-book",          "#1d4ed8"),
    ("inventory", "Inventory",  "inventory",     "fa-solid fa-boxes-stacked", "#0891b2"),
    ("hr",        "HR",         "hr",            "fa-solid fa-user-tie",      "#0d9488"),
    # Its own module, as on the web. A change request is raised against any
    # transaction — the model happens to live in hatchery/models.py, which is
    # the only reason the phone had it filed under Hatchery.
    ("change_requests", "Change Requests", "change_requests",
     "fa-solid fa-file-pen", "#64748b"),
    ("user",      "Users",      "user",          "fa-solid fa-user-shield",   "#4f46e5"),
    ("sms",       "SMS",        "notifications", "fa-solid fa-comment-sms",   "#2563eb"),
]

#: mobile module key -> nav group key
MODULE_NAV = {key: nav for key, _t, nav, _i, _c in MOBILE_MODULES}

#: nav group key -> mobile module key (the inverse; navs with no phone module
#: — e.g. tracking — are simply absent and are never gated by this page)
NAV_MODULE = {nav: key for key, nav in MODULE_NAV.items()}

ALL_KEYS = [key for key, *_rest in MOBILE_MODULES]

#: The order the app had before it followed the ERP menu. A saved order that only
#: repeats it was never arranged by anyone, so it follows the menu too.
_FIRST_ORDER = ["broiler", "hatchery", "layer", "inventory", "sales", "purchase", "account",
                "hr", "sms", "user", "change_requests"]


def rearranged(positions):
    """Whether ``{module_key: position}`` is an order somebody actually chose."""
    saved = sorted(positions, key=lambda k: (positions[k], ALL_KEYS.index(k) if k in ALL_KEYS else 99))
    return saved != sorted(positions, key=lambda k: _FIRST_ORDER.index(k) if k in _FIRST_ORDER else 99)

#: The actions the phone can be held to. Deliberately four, not the web
#: matrix's eight: ``save``/``update``/``favorite`` are already listed in
#: ``user.access.UNENFORCED_ACTIONS`` as ticks nothing reads, and there is no
#: printing on the phone. A column that controls nothing is worse than a
#: missing one — see the sort-order field this registry replaced.
MOBILE_ACTIONS = ["view", "add", "edit", "delete", "upload"]

#: The screens from which the app sends files, and so the only ones offering
#: Upload.  A phone screen that starts attaching files belongs here.  Trip
#: photos are not here: logging one's own trip is field work, as on the web.
PHONE_UPLOAD_TABS = frozenset({
    "daily_entry_list", "bird_sale_list", "bird_sale_receipt_list", "farm_location_capture_list",
    "ready_bird_lifting_list", "chicks_placement_list", "medicine_entry_list",
    "farmer_farm_setup_request_list", "general_purchase_list",
    "petty_expense_list", "transfer_charge_list", "gc_settlement", "farmer_gc_payment",
    "egg_purchase_list", "egg_grading_list", "tray_set_list", "hatch_entry_list",
    "delivery_challan_list", "chick_sale_list", "chick_sale_receipt_list",
    "chicks_purchase_list", "payment_list", "debit_note_list", "credit_note_list",
    "sales_invoice_list", "sales_receipt_list", "customer_debit_note_list",
    "customer_credit_note_list",
    "stock_transfer_list", "medicine_transfer_list", "inventory_adjustment_list",
    "stock_issue_list", "stock_receive_list",
})


#: Screens that do fewer things than View/Add/Edit/Delete, so no box is offered that decides
#: nothing. Mark Attendance saves a day's grid: there is no separate add or delete.
SCREEN_ACTION_SETS = {"mark_attendance": ["view", "edit"], "self_attendance": ["view"]}


def screen_actions(tab):
    """The actions a phone screen has."""
    if tab in SCREEN_ACTION_SETS:
        return list(SCREEN_ACTION_SETS[tab])
    return [a for a in MOBILE_ACTIONS if a != "upload" or tab in PHONE_UPLOAD_TABS]


def _ticked(values, action):
    """One saved tick, with an empty Upload following Add or Edit."""
    value = values["can_%s" % action]
    if action == "upload" and value is None:
        return values["can_add"] or values["can_edit"]
    return value

#: ``(resource_key, tab_code)`` for every screen the phone app actually has.
#:
#: The resource key is the mobile client's own — it must match ``RESOURCE_TABS``
#: in ``mobile/src/api/permissions.ts``, and a test asserts the two agree so
#: drift is caught rather than discovered. Titles are NOT stored here: they come
#: from ``user.access.MODULE_REGISTRY`` at read time, so a screen renamed on the
#: web is renamed here too and there is no fourth list to keep in step.
#:
#: 142 web tabs exist; only these have a phone screen behind them. Listing the
#: rest would put ~350 checkboxes on the page that control nothing.
PHONE_SCREENS = [
    # Broiler
    ("broiler-daily-entries", "daily_entry_list"),
    ("broiler-medicine-vaccine", "medicine_entry_list"),
    ("broiler-farm-location-capture", "farm_location_capture_list"),
    ("broiler-farmer-farm-setup-request", "farmer_farm_setup_request_list"),
    ("hr-supervisor-trips", "supervisor_trip_report"),
    ("broiler-bird-sales", "bird_sale_list"),
    ("ready-bird-lifting", "ready_bird_lifting_list"),
    ("broiler-sale-receipts", "bird_sale_receipt_list"),
    ("broiler-chicks-placement", "chicks_placement_list"),
    ("broiler-farms", "branch_farm"),
    ("broiler-sheds", "broiler_farm_shed"),
    ("broiler-batches", "broiler_batch"),
    ("broiler-farmer-groups", "farmer_group"),
    ("broiler-regions", "region"),
    ("broiler-branches", "branch_template"),
    ("broiler-lines", "broiler_line"),
    ("broiler-supervisors", "supervisor_template"),
    ("broiler-breeds", "breed"),
    ("broiler-breed-standards", "breed_standard"),
    ("broiler-diseases", "broiler_disease"),
    ("broiler-bird-categories", "bird_category"),
    ("broiler-feed-phases", "feed_phase_master_list"),
    ("broiler-growing-charges", "growing_charge"),
    ("broiler-gc-settlements", "gc_settlement"),
    ("broiler-gc-payments", "farmer_gc_payment"),
    # Hatchery
    ("hatchery-egg-purchases", "egg_purchase_list"),
    ("hatchery-egg-gradings", "egg_grading_list"),
    ("hatchery-hatch-settings", "hatchery_list"),
    ("hatchery-tray-settings", "tray_set_list"),
    ("hatchery-hatch-entries", "hatch_entry_list"),
    ("hatchery-chick-sales", "chick_sale_list"),
    ("hatchery-chick-sale-receipts", "chick_sale_receipt_list"),
    ("hatchery-delivery-challans", "delivery_challan_list"),
    ("env-hubs", "env_hub_list"),
    ("env-sensors", "env_sensor_list"),
    ("env-alerts", "env_alert_list"),
    ("whatsapp-templates", "whatsapp_templates"),
    ("whatsapp-messages", "whatsapp_history"),
    ("alert-rules", "alert_rule_list"),
    ("hatchery-expenses", "hatchery_expense_list"),
    ("hatchery-expense-types", "expense_type_list"),
    ("hatchery-hatcheries", "hatchery_master_list"),
    ("hatchery-setters", "setter_list"),
    ("hatchery-hatchers", "hatcher_list"),

    # Change Requests — its own nav on the web, and now its own phone module,
    # so the screen can finally be gated rather than listed as ungatable.
    ("hatchery-change-requests", "change_requests"),
    # Inventory
    ("inventory-item-categories", "item_category"),
    ("inventory-items", "items"),
    ("inventory-price-list", "item_price_list"),
    ("inventory-sectors", "sector"),
    ("inventory-uom", "unit_of_measurement"),
    ("inventory-warehouses", "warehouse"),
    ("inventory-stock-transfers", "stock_transfer_list"),
    ("inventory-transfer-charges", "transfer_charge_list"),
    ("inventory-medicine-transfers", "medicine_transfer_list"),
    ("inventory-adjustments", "inventory_adjustment_list"),
    ("inventory-stock-issues", "stock_issue_list"),
    ("inventory-stock-receives", "stock_receive_list"),
    # Account
    ("account-financial-years", "fin_year"),
    ("account-chart-of-accounts", "coa"),
    ("account-bank-cash", "bank_cash"),
    ("account-organization-centres", "organization_centre"),
    ("account-company-profiles", "company_profile"),
    ("account-terms", "terms"),
    ("account-vouchers", "vouchers"),
    ("account-petty-expenses", "petty_expense_list"),
    # Sales
    ("sales-invoices", "sales_invoice_list"),
    ("sales-receipts", "sales_receipt_list"),
    ("sales-customer-debit-notes", "customer_debit_note_list"),
    ("sales-customer-credit-notes", "customer_credit_note_list"),
    ("sales-customers", "customer"),
    ("sales-customer-groups", "customer_groups"),
    ("sales-prices", "sales_price_master"),
    # Purchase
    ("purchase-general-purchases", "general_purchase_list"),
    ("purchase-chicks-purchases", "chicks_purchase_list"),
    ("purchase-supplier-payments", "payment_list"),
    ("purchase-debit-notes", "debit_note_list"),
    ("purchase-credit-notes", "credit_note_list"),
    ("purchase-suppliers", "supplier"),
    ("purchase-vendor-groups", "vendor_groups"),
    ("purchase-tax-masters", "tax_master"),
    # HR
    ("hr-employees", "employee_list"),
    ("hr-attendance", "employee_attendance"),
    ("hr-my-attendance", "self_attendance"),
    ("hr-mark-attendance", "mark_attendance"),
    ("hr-leaves", "leave_employee"),
    ("hr-leave-dates", "employee_leave_details"),
    ("hr-payroll", "payroll"),
    ("hr-employee-payments", "employee_payment_list"),
    ("hr-employee-advances", "employee_advance_list"),
    ("hr-designations", "designation"),
    ("hr-groups", "employee_group"),
    ("hr-salary-components", "salary_component"),
    # Users
    ("user-users", "create_user"),
    ("user-groups", "user_groups"),
    ("user-group-permissions", "assign_groups"),
    # SMS
    ("sms-templates", "sms_templates"),
    ("sms-messages", "sms_history"),
    ("sms-settings", "sms_settings"),
]

#: ``(report_key, tab_code)`` for the hub's report tiles.
#:
#: Kept separate from PHONE_SCREENS because a report is **view-only** — there
#: is nothing to add, edit or delete — so it gets one column, not four. Mixing
#: them into the screens list would put three permanently meaningless boxes on
#: every report row, which is the trap this whole registry is shaped to avoid.
#:
#: Must match ``REPORT_TABS`` in ``mobile/src/api/permissions.ts``; a test
#: compares them. ``mortality-trend`` is absent on purpose: no web report backs
#: it, so there is no permission to inherit and it stays ungated.
PHONE_REPORTS = [
    # Broiler
    ("live-flock", "live_flock_summary_report"),
    ("batch-summary", "broiler_batch_report"),
    ("chicks-placement", "chicks_placement_report"),
    ("day-record", "day_record_report"),
    ("feed-dispatch", "feed_dispatch_stock_report"),
    ("lifting", "lifting_report"),
    ("farm-detailed-daily-entry", "farm_detailed_daily_entry_report"),
    ("production-pl", "production_pl_report"),
    ("production-cost", "production_cost_report"),
    ("farmer-farm", "farmer_farm_report"),
    ("batch-wise-feed-scheduling", "batch_wise_feed_scheduling_report"),
    ("gc-realization", "gc_realization_report"),
    # The supervisor's route screens, drawn in the Broiler hub beside the reports. View-only: opening
    # one is all this page can decide; what is done inside (planning a round) follows the web.
    ("farm-map-planner", "farm_map_planner"),
    ("farm-distance-finder", "farm_distance_finder"),
    ("farm-route-history", "route_history"),
    ("farm-route-reports", "route_reports"),
    # Hatchery
    ("hatch-performance", "hatchery_report"),
    ("egg-intake", "egg_purchase_report"),
    ("incubation", "incubation_report"),
    ("delivery-challan", "delivery_challan_report"),
    ("chick-sale", "chick_sale_report"),
    # Account
    ("ledger", "ledger_report"),
    ("profit-loss", "profit_loss_report"),
    ("balance-sheet", "balance_sheet_report"),
    ("cost-center", "cost_center_report"),
    ("branch-summary", "branch_summary_report"),
    ("journal-voucher", "journal_voucher_report"),
    # Inventory
    ("item-ledger", "item_ledger_report"),
    ("stock-transfer", "stock_transfer_report"),
    ("stock", "stock_report"),
    ("item-summary", "item_summary_report"),
    ("negative-stock", "negative_stock_report"),
    ("inventory-adjustment", "inventory_adjustment_report"),
    ("inventory-received", "inventory_received_report"),
    ("inventory-issued", "inventory_issued_report"),
    # Sales / Purchase
    ("customer-ledger", "customer_ledger"),
    ("customer-balance", "customer_balance"),
    ("purchase", "purchase_report"),
    ("supplier-ledger", "supplier_ledger"),
    ("supplier-balance", "supplier_balance"),
    ("customer-list", "customer_list_report"),
    ("supplier-list", "supplier_list_report"),
    ("customer-receipt", "customer_receipt_report"),
    ("farmer-ledger", "farmer_ledger_report"),
    ("farmer-reconciliation", "farmer_reconciliation_report"),
    ("transfer-charges", "transfer_charges_report"),
    ("petty-expense", "petty_expense_report"),
    ("petty-cash", "petty_cash_statement"),
    # HR
    ("team-attendance", "team_attendance"),
    ("daily-attendance", "daily_attendance"),
    ("attendance-register", "hr_attendance_report"),
    ("leave-register", "hr_leave_report"),
    ("payroll-register", "hr_payroll_report"),
    ("employee-master", "hr_employee_report"),
]

#: Hub tiles that deliberately have no permission mapping, and why.
#:
#: A tile absent from PHONE_SCREENS is **ungated** — the app shows it to anyone
#: who can open its module. That is defensible for these two and was a bug for
#: the eleven inventory screens, and nothing distinguished the two cases until
#: this list existed. A test holds every hub tile to "mapped, or named here",
#: so the next forgotten screen fails the suite instead of shipping open.
UNGATED_SCREENS = {
    "broiler-farmers":
        "Shares the branch_farm tab with broiler-farms; a second row would "
        "emit a duplicate checkbox name and one would overwrite the other.",
    "hr-vehicles":
        "A driver's own vehicles, narrowed to them by the API. There is no web "
        "page and no permission to inherit: it is their reference data, like a "
        "profile, and gating it would only stop someone maintaining their own "
        "list. Sharing the trip tab was the alternative and would emit that "
        "tab twice in the editor.",
}

#: ``(tab_code, url_name)`` for every web page the phone opens in its in-app browser.
#:
#: These are the web tabs the phone has no screen of its own for. The phone does not carry a copy of
#: this list: the server sends it (``/auth/permissions`` -> ``web_screens``), so a page added here
#: appears in the app's module hubs without an app rebuild, the way Layer's screens do. Each is
#: view-only on this page, because the page itself is the web page and the web enforces what it
#: lets the user do there.
#:
#: ``url_name`` is a Django URL name, resolved with ``reverse()``; it is also what the in-app
#: browser's login link is allowed to land on (see ``user.views.MOBILE_REPORT_URL_NAMES``).
#: Titles, sections and the module a screen sits under come from ``user.access.MODULE_REGISTRY``.
#:
#: Left out on purpose: Single Batch Daily Entry (the phone's Daily Entries is the same register),
#: the SMS and WhatsApp "transaction" tabs (they are the data sources behind Transaction Messaging,
#: which is listed, and have no page of their own), and Layer's Access & Workflow Settings (Layer's
#: hub is drawn from the server's manifest, not from this list).
WEB_SCREENS = [
    # Broiler
    ("activity_log", "activity_log"),
    ("broiler_batch_daily_card_report", "broiler_batch_daily_card_report"),
    ("visit_analytics", "visit_analytics"),
    # Hatchery
    ("env_dashboard", "env_dashboard"),
    ("env_tapo_account", "env_tapo_account"),
    ("env_default_thresholds", "env_default_thresholds"),
    # Inventory
    ("warehouse_mapping", "warehouse_mapping"),
    ("linked_tree", "linked_tree"),
    # Account
    ("organization_centre_mapping", "organization_centre_mapping"),
    # Sales
    # HR
    ("tracking_dashboard", "tracking_dashboard"),
    ("tracking_attendance", "tracking_attendance"),
    ("tracking_visits", "tracking_visits"),
    ("tracking_expenses", "tracking_expenses"),
    ("tracking_routes", "tracking_routes"),
    ("tracking_reports", "tracking_reports"),
    ("tracking_geofences", "tracking_geofences"),
    ("tracking_alerts", "tracking_alerts"),
    ("tracking_settings", "tracking_settings"),
    # Users
    ("dashboard_access", "dashboard_access"),
    ("mobile_access", "mobile_access"),
    ("employee_access", "employee_access"),
    ("offline_sync_monitor", "offline_sync_monitor"),
    ("user_analytics", "user_analytics"),
    ("user_attendance", "user_attendance"),
    ("duplicate_analyser", "duplicate_analyser"),
    ("picklists", "picklists"),
    ("field_bindings", "field_bindings"),
    # SMS / notifications
    ("whatsapp_settings", "whatsapp_settings"),
    ("notification_transaction", "notification_transaction"),
    ("whatsapp_conversations", "whatsapp_conversations"),
    # Alerts: a web module of its own with no phone module, so its pages sit under Users.
    ("send_notification", "alerthub:send_notification"),
    ("alert_catalog", "alerthub:alert_catalog"),
]

WEB_SCREEN_TABS = frozenset(tab for tab, _url in WEB_SCREENS)
WEB_SCREEN_URLS = dict(WEB_SCREENS)

#: A web module with no module of its own on the phone -> the phone module that shows its pages.
WEB_HOME_NAV = {"alerts": "user"}

SCREEN_TABS = [tab for _key, tab in PHONE_SCREENS]
REPORT_TAB_LIST = [tab for _key, tab in PHONE_REPORTS]
RESOURCE_TABS = dict(PHONE_SCREENS)
REPORT_TABS = dict(PHONE_REPORTS)

#: Every tab Mobile Access has an opinion about. A tab outside this set has no
#: phone surface, so refusing it would deny something this page never claimed
#: to decide.
GOVERNED_TABS = set(SCREEN_TABS) | set(REPORT_TAB_LIST)


@functools.lru_cache(maxsize=1)
def _layer_screens():
    """``((tab, kind), …)`` for Layer's phone screens, read from the server's own manifest sources.

    Layer is deliberately not in ``PHONE_SCREENS``: that list is mirrored into the app's code, and a screen
    added there would need an app rebuild every time Layer changes. The phone renders Layer from a manifest the
    server writes, and the Layer API already asks ``mobile_can`` for every screen, so listing the same screens
    here is all it takes for Mobile Access to govern them. Lazy: ``layer.api`` imports a great deal."""
    from layer.api import phone_tabs

    return tuple(phone_tabs())


def governed_tabs():
    """Every tab Mobile Access has an opinion about: the app's screens and reports, Layer's screens, and the
    web pages the phone opens in its browser."""
    return GOVERNED_TABS | WEB_SCREEN_TABS | {tab for tab, _kind in _layer_screens()}


def view_only_tabs():
    """Tabs with one meaningful action: the reports, the web pages, Layer's reports, and Layer's dashboard."""
    return (set(REPORT_TABS.values()) | WEB_SCREEN_TABS
            | {tab for tab, kind in _layer_screens() if kind in ("report", "dashboard")})


def _web_screen_icon(title):
    """A MaterialCommunityIcons name for a web page's tile, picked from the words of its title (not its
    section: every tracking page sits under "Trip And Route"); the app falls back to a neutral icon for a
    name it does not know."""
    words = title.lower()
    for needles, icon in (
        (("mapping", "tree"), "sitemap"),
        (("map", "route", "geofence", "visit"), "map-marker-path"),
        (("attendance",), "calendar-check-outline"),
        (("payment", "advance", "salary", "payroll"), "cash"),
        (("alert", "notification"), "bell-outline"),
        (("whatsapp", "conversation", "messaging"), "message-text-outline"),
        (("sensor", "hub"), "access-point"),
        (("dashboard", "analytics", "analyser"), "view-dashboard-outline"),
        (("setting", "threshold", "account", "access", "binding", "picklist"), "cog-outline"),
        (("report", "register", "ledger", "statement", "list", "log"), "file-chart-outline"),
    ):
        if any(n in words for n in needles):
            return icon
    return "web"


@functools.lru_cache(maxsize=1)
def web_screen_rows():
    """``[{tab, url_name, title, section, module}]`` for every web page the phone can open, in registry order.

    ``module`` is the phone module whose hub shows it. A page the registry does not know, or one whose
    module has no home on the phone, is left out rather than shown unplaced."""
    from user.access import iter_tabs, section_title

    wanted = WEB_SCREEN_URLS
    rows = []
    for nav, section, code, label, _extra in iter_tabs():
        if code not in wanted:
            continue
        module = NAV_MODULE.get(WEB_HOME_NAV.get(nav, nav))
        if module is None:
            continue
        # The title people read, as the app's own menu and the permission screens use it: the phone
        # drops a page its own tile already covers only when the section names match, so a stored
        # label ("Utilities") against the phone's "Tools & Utilities" listed the page a second time.
        rows.append({"tab": code, "url_name": wanted[code], "title": label,
                     "section": section_title(nav, section),
                     "module": module, "icon": _web_screen_icon(label)})
    return rows


def _tab_labels():
    """``{tab_code: label}`` from the web registry — the single title source."""
    from user.access import iter_tabs

    return {code: label for _nav, _section, code, label, _extra in iter_tabs()}


def _tab_navs():
    """``{tab_code: nav}`` so a screen knows which phone module owns it."""
    from user.access import NAV_GROUPS

    return {code: nav for nav, codes in NAV_GROUPS.items() for code in codes}


def _tab_order():
    """``{tab_code: position}`` in registry order — the order the web matrix
    and the navbar both use.

    Without this the tree came out in ``PHONE_SCREENS`` order, so a module's
    sections appeared in whatever order their first screen happened to be
    listed: Broiler opened with Transactions because Daily Entry leads that
    list, while the web opens with Master. Two trees over the same registry
    disagreeing about its order is worse than either order alone.
    """
    from user.access import iter_tabs

    return {code: index
            for index, (_nav, _section, code, _label, _extra) in enumerate(iter_tabs())}


def _tab_sections():
    """``{tab_code: section label}`` — Master / Transactions / Reports / …

    Taken from the same registry the web matrix draws its middle tier from, so
    the two trees group identically. A screen the registry does not place falls
    back to "Screens" rather than vanishing.
    """
    from user.access import iter_tabs, section_title

    # The title people read ("Tools & Utilities"), not the registry's stored label.
    return {code: section_title(nav, section) for nav, section, code, _label, _extra in iter_tabs()}


def screen_tree():
    """``[(module_key, title, [(section, [screen, …]), …]), …]``.

    The editor's shape: module → section → screen, matching the Web Access
    matrix tier for tier so an administrator reads one tree, not two. Sections
    keep registry order, which is also navbar order.

    ``screens_by_module`` stays flat and is what saving and the preview walk —
    they care about every screen exactly once, not about how it is grouped.
    """
    sections, order = _tab_sections(), _tab_order()
    last = len(order)
    out = []
    for key, title, rows in screens_by_module():
        grouped = {}
        for row in rows:
            grouped.setdefault(sections.get(row["tab"], "Screens"), []).append(row)

        # Registry order throughout: screens within a section, and sections by
        # where the registry first mentions them — which is what the web matrix
        # and the navbar show.
        blocks = []
        for label, screens in grouped.items():
            screens.sort(key=lambda r: order.get(r["tab"], last))
            blocks.append((label, screens))
        blocks.sort(key=lambda b: min(order.get(r["tab"], last) for r in b[1]))
        out.append((key, title, blocks))
    return out


def screens_by_module():
    """``[(module_key, title, [screen, …]), …]`` in MOBILE_MODULES order.

    Each screen is ``{"key", "tab", "title"}``. A phone screen whose tab is not
    in the web registry is dropped rather than shown label-less — that only
    happens when the two lists have drifted, which the registry test catches.
    """
    labels, navs = _tab_labels(), _tab_navs()
    by_nav = {}
    for source, kind in ((PHONE_SCREENS, "screen"), (PHONE_REPORTS, "report")):
        for key, tab in source:
            nav = navs.get(tab)
            if nav is None or tab not in labels:
                continue
            by_nav.setdefault(WEB_HOME_NAV.get(nav, nav), []).append({
                "key": key, "tab": tab, "title": labels[tab],
                "kind": kind,
                "actions": ["view"] if kind == "report" else screen_actions(tab),
            })
    # Web pages the phone opens in its browser: one View box each, under the module that shows them.
    for tab, _url in WEB_SCREENS:
        nav = navs.get(tab)
        if nav is None or tab not in labels:
            continue
        by_nav.setdefault(WEB_HOME_NAV.get(nav, nav), []).append({
            "key": tab, "tab": tab, "title": labels[tab], "kind": "web", "actions": ["view"],
        })
    # Layer: described by the server, so the rows below follow whatever its manifest offers.
    for tab, kind in _layer_screens():
        nav = navs.get(tab)
        if nav is None or tab not in labels:
            continue
        view_only = kind in ("report", "dashboard")
        by_nav.setdefault(nav, []).append({
            "key": tab, "tab": tab, "title": labels[tab],
            "kind": "report" if kind == "report" else "screen",
            "actions": ["view"] if view_only else screen_actions(tab),
        })

    out = []
    for key, title, nav, _icon, _colour in MOBILE_MODULES:
        # Screens first, then reports — the hub draws them in that order too.
        rows = sorted(by_nav.get(nav, []), key=lambda r: r["kind"] != "screen")
        out.append((key, title, rows))
    return out


def all_modules():
    """``(key, title, nav, icon, colour)`` for every switchable module."""
    return list(MOBILE_MODULES)


def group_preferences(group):
    """``{module_key: position}`` for the modules this group enables.

    ``None`` when the group has no rows at all, which means *unconfigured* —
    every module its tabs allow, exactly as the app behaved before this page.
    Distinguishing "no rows" from "all rows off" matters: the second is a real
    choice (show nothing on the phone) and must not be read as the first.
    """
    from user.models import GroupMobileAccess

    rows = list(GroupMobileAccess.objects.filter(group=group))
    if not rows:
        return None
    return {r.module_key: r.position for r in rows if r.enabled}


def mobile_preferences(user):
    """``{module_key: position}`` across all of the user's groups, or ``None``.

    Union, at the earliest position any group gives it — the same way the tab
    matrix combines groups. ``None`` when no group the user belongs to has been
    configured, so an untouched system keeps working.
    """
    if not getattr(user, "is_authenticated", False):
        return None
    return _cached("prefs", user, lambda: _build_mobile_preferences(user))


def own_phone_setup(user):
    """True when this person's own phone setup is switched on and has been saved.

    Then ``UserMobileAccess`` and ``UserMobileTabPermission`` decide for them
    instead of their groups' Mobile Access, and neither their groups nor the web
    matrix is consulted. Off, or on with nothing saved, the groups answer."""
    if not getattr(user, "pk", None):
        return False
    return _cached("own", user, lambda: _build_own_phone_setup(user))


def _build_own_phone_setup(user):
    from user.models import UserMobileTabPermission, UserProfile

    return bool(UserProfile.objects.filter(user=user, individual_mobile=True).exists()
                and UserMobileTabPermission.objects.filter(user=user).exists())


def _build_mobile_preferences(user):
    from user.models import GroupMobileAccess, UserMobileAccess

    if own_phone_setup(user):
        own = list(UserMobileAccess.objects.filter(user=user))
        if not own:
            return None         # screens decide; no module switch saved
        return {r.module_key: r.position for r in own if r.enabled}

    rows = list(
        GroupMobileAccess.objects.filter(group__in=user.groups.all())
        .values_list("module_key", "enabled", "position")
    )
    if not rows:
        return None

    out = {}
    for key, enabled, position in rows:
        if not enabled:
            continue
        if key not in out or position < out[key]:
            out[key] = position
    return out


def allowed_mobile_navs(user, web_navs):
    """Narrow ``web_navs`` (nav keys from the tab matrix) by Mobile Access.

    ``web_navs`` is what the matrix already permits; the result is what the
    phone should show. Navs with no mobile module — nothing on the phone maps
    to them — pass through untouched rather than being silently dropped.
    """
    prefs = mobile_preferences(user)
    if prefs is None:
        return set(web_navs)
    decided = decided_modules(user)
    return {
        nav for nav in web_navs
        if nav not in NAV_MODULE
        or NAV_MODULE[nav] in prefs
        # A module the registry gained since the last save was never offered,
        # so it is undecided rather than off.
        or NAV_MODULE[nav] not in decided
    }


# ---------------------------------------------------------------------------
# Caching
# ---------------------------------------------------------------------------
#
# ``MatrixPermission`` calls ``mobile_can`` on every mobile API request, and
# that reads two tables — so adding this gate roughly doubled the permission
# queries the API runs. Both reads are per user and change rarely, which is the
# shape a cache fits.
#
# Invalidation is by version number rather than by key: a configuration change
# affects every member of a group, and working out who they are costs more than
# the read it would save. Bumping one counter retires every cached answer at
# once, which is the right trade for something that changes a few times a week.
#
# Note LocMemCache is per-process: with several gunicorn workers each warms its
# own copy, so this trims repeat reads rather than guaranteeing one per change.
# The version key lives in the same cache, so a bump only retires the entries
# in *this* process — hence the short TTL as a backstop, which is what actually
# bounds staleness across workers.

CACHE_SECONDS = 300
_VERSION_KEY = "mobile_access:version"


def cache_version():
    from django.core.cache import cache

    version = cache.get(_VERSION_KEY)
    if version is None:
        version = 1
        cache.set(_VERSION_KEY, version, None)
    return version


def invalidate():
    """Retire every cached answer. Called whenever the inputs change."""
    from django.core.cache import cache

    try:
        cache.incr(_VERSION_KEY)
    except ValueError:          # key absent or expired — nothing to retire
        cache.set(_VERSION_KEY, 1, None)


def _cached(prefix, user, build):
    """Read-through cache for one user's answer.

    Keyed on the user, so a membership change has to bump the version too —
    which it does, via the m2m signal in user.signals. Anonymous and
    unsaved users are never cached; there is nothing stable to key on.
    """
    from django.core.cache import cache

    pk = getattr(user, "pk", None)
    if not pk:
        return build()

    key = f"mobile_access:{prefix}:{cache_version()}:{pk}"
    hit = cache.get(key)
    if hit is not None:
        # ``None`` is a meaningful answer here ("unconfigured"), so it is
        # stored wrapped — an unwrapped None is indistinguishable from a miss.
        return hit["value"]

    value = build()
    cache.set(key, {"value": value}, CACHE_SECONDS)
    return value


def group_screen_perms(group):
    """``{tab_code: {action: bool}}`` for one group, or ``None`` if unconfigured.

    ``None`` means no rows at all — keep whatever the web matrix allows, the
    same convention the module switch and the tab matrix both use.
    """
    from user.models import GroupMobileTabPermission

    rows = list(GroupMobileTabPermission.objects.filter(group=group))
    if not rows:
        return None
    out = {}
    for row in rows:
        values = {"can_%s" % action: getattr(row, "can_%s" % action)
                  for action in MOBILE_ACTIONS}
        out[row.tab_code] = {action: _ticked(values, action)
                             for action in MOBILE_ACTIONS}
    return out


def screen_perms(user):
    """``{tab_code: {action: bool}}`` across the user's groups, or ``None``.

    Union: an action granted by any group is granted, matching how the tab
    matrix combines groups. ``None`` when no group of theirs has rows.
    """
    if not getattr(user, "is_authenticated", False):
        return None
    return _cached("screens", user, lambda: _build_screen_perms(user))


def _build_screen_perms(user):
    from user.models import GroupMobileTabPermission, UserMobileTabPermission

    if own_phone_setup(user):
        out = {}
        for row in UserMobileTabPermission.objects.filter(user=user):
            values = {"can_%s" % a: getattr(row, "can_%s" % a) for a in MOBILE_ACTIONS}
            out[row.tab_code] = {a: _ticked(values, a) for a in MOBILE_ACTIONS}
        return out

    rows = list(
        GroupMobileTabPermission.objects.filter(group__in=user.groups.all())
        .values("tab_code", *[f"can_{a}" for a in MOBILE_ACTIONS])
    )
    if not rows:
        return None

    out = {}
    for row in rows:
        current = out.setdefault(row["tab_code"],
                                 {a: False for a in MOBILE_ACTIONS})
        for action in MOBILE_ACTIONS:
            if _ticked(row, action):
                current[action] = True
    return out


def decided_modules(user):
    """Module keys this user's groups have actually saved an answer for.

    Same distinction the dashboard needs: an enabled-only map cannot tell
    "switched off" from "added to the registry after this group was last
    saved". A save writes every module, so a key with no row was never offered
    to the administrator — treating it as off would hide a new module from
    every configured group while the editor showed its switch on.
    """
    if not getattr(user, "is_authenticated", False):
        return set()
    return _cached("mod_keys", user, lambda: _build_decided_modules(user))


def _build_decided_modules(user):
    from user.models import GroupMobileAccess, UserMobileAccess

    if own_phone_setup(user):
        return set(UserMobileAccess.objects.filter(user=user).values_list("module_key", flat=True))
    return set(GroupMobileAccess.objects.filter(group__in=user.groups.all())
               .values_list("module_key", flat=True))


def decided_screens(user):
    """Tab codes this user's groups have saved an answer for. See above."""
    if not getattr(user, "is_authenticated", False):
        return set()
    return _cached("scr_keys", user, lambda: _build_decided_screens(user))


def _build_decided_screens(user):
    from user.models import GroupMobileTabPermission, UserMobileTabPermission

    if own_phone_setup(user):
        return set(UserMobileTabPermission.objects.filter(user=user).values_list("tab_code", flat=True))
    return set(GroupMobileTabPermission.objects.filter(group__in=user.groups.all())
               .values_list("tab_code", flat=True))


def mobile_can(user, tab_code, action="view"):
    """The module switch and screen row of Mobile Access for one screen and action.

    For a request from the phone ``user_can`` already answers from the same switch and row
    (``phone_verdict``), so the API's second ask agrees with its first.  Asked on its own, this
    never grants anything: unconfigured at either level means "no opinion", which is a yes here.

    An action outside ``MOBILE_ACTIONS`` (print, save, favorite…) is not
    something this page claims to govern, so it passes through.
    """
    from user.access import _user_is_unrestricted

    if _user_is_unrestricted(user):
        return True
    if not tab_is_mobile_allowed(user, tab_code):
        return False
    if action not in MOBILE_ACTIONS:
        return True

    perms = screen_perms(user)
    if perms is None:
        return True
    if tab_code not in governed_tabs():
        return True             # no phone surface owns it — not ours to refuse
    if tab_code in view_only_tabs() and action != "view":
        return True             # a report has only one meaningful action
    if tab_code not in decided_screens(user):
        return True             # added to the registry since the last save
    return bool(perms.get(tab_code, {}).get(action, False))


def phone_configured(user):
    """Whether any of the user's groups has been set up on the Mobile Access page.

    Until one has, the phone follows the Web Access matrix, as it did before this page existed.
    """
    return mobile_preferences(user) is not None or screen_perms(user) is not None


def _own_matrix_caps(user):
    """``(on personal permissions, screens a module rules person by person)``.

    Mobile Access is set per group.  Someone switched to personal permissions on the web, or given
    their own settings for a module's screens, was narrowed one person at a time, and the phone
    gives them no personal setting of its own yet, so what was set for them still caps the phone.
    """
    from user.access import module_screen_rights, uses_individual_permissions

    individual = uses_individual_permissions(user)
    return individual, (set() if individual else module_screen_rights(user)[0])


def phone_verdict(user, tab_code, action="view", caps=None):
    """The phone's own answer for one screen and action: ``True``, ``False``, or ``None``.

    ``None`` means Mobile Access has no say, and the caller falls back to the Web Access matrix: the
    user has no group set up on the Mobile Access page; the tab has no screen on the phone; the
    action is one the page does not govern (print, WhatsApp…); or the registry gained the screen
    after the group was last saved.

    Otherwise the group's Mobile Access alone decides, whatever Web Access says either way.  The
    one exception is somebody on personal permissions, who stays held to those too.
    Save and Update, which the web keeps as separate ticks, follow Add and Edit.
    """
    from user.access import _user_is_unrestricted, web_user_can

    if not getattr(user, "is_authenticated", False) or _user_is_unrestricted(user):
        return None
    if tab_code not in governed_tabs():
        return None
    mapped = {"save": "add", "update": "edit"}.get(action, action)
    if mapped not in MOBILE_ACTIONS:
        return None
    if not phone_configured(user):
        return None

    if not tab_is_mobile_allowed(user, tab_code):
        return False
    perms = screen_perms(user)
    if perms is None or tab_code not in decided_screens(user):
        return None
    if tab_code in view_only_tabs() and mapped != "view":
        return None
    verdict = bool(perms.get(tab_code, {}).get(mapped, False))
    if not verdict:
        return False

    if own_phone_setup(user):
        return True             # their own phone setup is the whole answer
    individual, ruled = caps if caps is not None else _own_matrix_caps(user)
    if individual or tab_code in ruled:
        return bool(web_user_can(user, tab_code, mapped))
    return True


def phone_view_tabs(user, web_tabs):
    """The tabs the phone may open: ``web_tabs`` with the phone's own screens decided by Mobile Access.

    A tab with no screen on the phone keeps its web answer; a screen of the phone is in the set when
    the group's Mobile Access gives it View.
    """
    from user.access import _user_is_unrestricted

    if _user_is_unrestricted(user) or not phone_configured(user):
        return set(web_tabs)
    caps = _own_matrix_caps(user)
    governed = governed_tabs()
    out = set(web_tabs) - governed
    for tab in governed:
        verdict = phone_verdict(user, tab, "view", caps=caps)
        if verdict is None:
            verdict = tab in web_tabs
        if verdict:
            out.add(tab)
    return out


def tab_is_mobile_allowed(user, tab_code):
    """Is the module that owns ``tab_code`` switched on for this user's phone?

    Hiding a module has to close its API too. Hiding it only in the menu would
    leave every endpoint behind it callable by anything holding the token,
    which is the same hole ``MatrixPermission`` was written to close for the
    web matrix — an access page whose decisions stop at the UI is not an access
    page.

    Open by default in three cases, each matching a rule the web matrix already
    follows: an unrestricted user (superuser / admin group) bypasses; a user
    whose groups are unconfigured is unrestricted here too; and a tab owned by
    no nav — or by a nav with no phone module — is left alone rather than
    guessed at.
    """
    from user.access import NAV_GROUPS, _user_is_unrestricted

    if _user_is_unrestricted(user):
        return True

    prefs = mobile_preferences(user)
    if prefs is None:
        return True

    for nav, codes in NAV_GROUPS.items():
        if tab_code in codes:
            # A page of a module the phone has no module for follows the module that shows it.
            nav = WEB_HOME_NAV.get(nav, nav)
            key = NAV_MODULE.get(nav)
            return True if key is None else key in prefs
    return True


def module_order(user):
    """Mobile module keys in the order the phone should lay out its home hub.

    Administrator order where one is configured, registry order otherwise —
    never alphabetical, which is what the endpoint used to return and is why
    the editor's sort column controlled nothing for its first version.

    Only modules the user can actually open are listed, so the client can lay
    out straight from this without re-filtering.
    """
    from user.access import allowed_nav_groups

    prefs = mobile_preferences(user)
    visible = allowed_mobile_navs(user, allowed_nav_groups(user))
    keys = [key for key in ALL_KEYS if MODULE_NAV[key] in visible]
    if prefs is None or not rearranged(prefs):
        return keys
    # Registry index breaks ties, so two modules sharing a position keep the
    # order the registry gives them rather than an arbitrary one.
    ordered = sorted((k for k in keys if k in prefs), key=lambda k: (prefs[k], ALL_KEYS.index(k)))
    # A module with no saved position joined the registry after the order was saved (Layer did).
    # It goes where the registry has it, behind the nearest module before it that is on show,
    # instead of dropping to the bottom.
    for key in (k for k in keys if k not in prefs):
        earlier = [k for k in reversed(ALL_KEYS[:ALL_KEYS.index(key)]) if k in ordered]
        ordered.insert(ordered.index(earlier[0]) + 1 if earlier else 0, key)
    return ordered


def unbuilt_by_module():
    """``{module_key: [{tab, title}, …]}`` — web tabs with no phone screen yet.

    The editor lists these, greyed and without checkboxes, under each module.
    Leaving them out entirely was the honest choice for *ticks* — a box that
    decides nothing is worse than no box — but it left an administrator who had
    granted a tab on the web with no explanation for why it never appears here.
    Naming them, and saying plainly that the app has no screen for them, costs
    nothing and answers the question at the place it gets asked.

    Excluded: tabs already governed (they have real rows above), and navs with
    no phone module at all.
    """
    labels = _tab_labels()
    from user.access import NAV_GROUPS

    out = {}
    for key, _title, nav, _icon, _colour in MOBILE_MODULES:
        rows = [
            {"tab": tab, "title": labels.get(tab, tab)}
            for tab in sorted(NAV_GROUPS.get(nav, set()))
            if tab not in governed_tabs() and tab in labels
        ]
        out[key] = sorted(rows, key=lambda r: r["title"])
    return out


def superuser_only_members(group):
    """``(members, superusers)`` counts, for the warning on the editor.

    Superusers bypass every gate here, so a group whose members are all
    superusers can be configured in full and change nothing. That is exactly
    how this feature's first bug report happened: the switches were right, the
    single member was a superuser, and the page said nothing.
    """
    members = list(group.user_set.values_list("is_superuser", flat=True))
    return len(members), sum(1 for is_super in members if is_super)


def modules_for_group(group, prefs_override=None):
    """Preview rows: what this group's phone home hub would show, and why not.

    Computed for the group rather than by impersonating a member, and each row
    says which gate stopped it — the tab matrix, or this page.

    ``prefs_override`` lets the editor preview the switches as they stand
    rather than as they were last saved; otherwise the button would show the
    database while you are mid-edit. ``{}`` is meaningful — nothing enabled.
    """
    from user.access import NAV_GROUPS
    from user.models import GroupTabPermission

    viewable = set(
        GroupTabPermission.objects.filter(group=group)
        .filter(_any_action())
        .values_list("tab_code", flat=True)
    )
    configured = GroupTabPermission.objects.filter(group=group).exists()
    prefs = group_preferences(group) if prefs_override is None else prefs_override
    saved = group_screen_perms(group)

    def reachable(code):
        """Whether the phone gets this tab: this page's answer where it has one, the web's where not."""
        if saved is not None and code in saved and code in governed_tabs():
            return bool(saved[code].get("view"))
        return (not configured) or code in viewable

    rows = []
    for index, (key, title, nav, icon, colour) in enumerate(MOBILE_MODULES):
        # No matrix rows at all → unrestricted, same rule as allowed_view_tabs. A screen set up on this
        # page counts for what it says, whatever the web says.
        by_matrix = any(reachable(code) for code in NAV_GROUPS.get(nav, set())) or (
            not configured and not NAV_GROUPS.get(nav))
        by_mobile = prefs is None or key in prefs
        rows.append({
            "key": key,
            "title": title,
            "nav": nav,
            "icon": icon,
            "colour": colour,
            "shown": by_matrix and by_mobile,
            "position": prefs.get(key, index) if prefs and rearranged(prefs) else index,
            "reason": (
                "" if by_matrix and by_mobile
                else "No permission on any of its screens" if not by_matrix
                else "Switched off here"
            ),
        })
    # Each module carries the screens that would appear inside it, so the
    # preview answers "and what can they do in there?" rather than stopping at
    # the hub — the question the matrix actually decides.
    screens = saved
    for row in rows:
        inside = next((s for k, _t, s in screens_by_module() if k == row["key"]), [])
        row["screens"] = [
            {
                "title": screen["title"],
                "actions": [
                    a for a in screen["actions"]
                    if (screens is None or screens.get(screen["tab"], {}).get(a))
                    and (
                        # Set up here: the saved tick is the answer. Otherwise the web matrix is.
                        (screens is not None and screen["tab"] in screens)
                        or not configured or screen["tab"] in viewable)
                ],
            }
            for screen in inside
        ]
        row["screens"] = [s for s in row["screens"] if s["actions"]]

    rows.sort(key=lambda r: (not r["shown"], r["position"]))
    return rows


def _any_action():
    """Q matching a permission row with any action ticked.

    "View" means *any* action throughout this system — granting only Add still
    activates the page — so the preview has to use the same rule or it would
    disagree with what the phone actually does.
    """
    from django.db.models import Q

    from user.access import ACTIONS

    query = Q()
    for action in ACTIONS:
        query |= Q(**{f"can_{action}": True})
    return query
