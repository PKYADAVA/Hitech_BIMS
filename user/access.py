# user/access.py
"""
Single source of truth for the Web-Access permission matrix.

`MODULE_REGISTRY` mirrors the application navigation (main navbar + module
sub-navs). It is organised as Module -> Section -> Tab, following the navbar:
the top level is the navbar module (Broiler, Hatchery, …), then the sections
inside it (Master / Transactions / Reports / …), then each *tab* which maps to a
stable ``code`` that is also the primary Django URL name for that page.

The same registry drives three things:
  * the Web-Access editor matrix (what rows/columns to render),
  * nav-hiding (which links a group is allowed to see), and
  * the view-guard middleware (which url-names require a "view" permission).

Keeping it in one place means adding a screen to the ERP only needs a new tab
entry here for it to appear in the permission matrix and be enforced.
"""

# The action columns shown in the matrix (screenshot: View/Add/Edit/Delete/
# Print/Update/Favorite). Each becomes a boolean column on GroupTabPermission.
ACTIONS = ["view", "add", "edit", "delete", "print", "upload", "whatsapp", "sms",
           "save", "update", "favorite"]
#: Column headings that capitalising the name would get wrong.
ACTION_LABELS = {"whatsapp": "WhatsApp", "sms": "SMS"}

# Columns that are stored but that nothing consults: "favorite" has no feature
# behind it. The editor marks it so nobody trusts a tick that does nothing.
UNENFORCED_ACTIONS = ["favorite"]

#: Stored but no longer drawn in the matrix: a tick nothing reads is a column
#: that misleads. The saved values are left as they are (the role screen does
#: not rewrite them), and a row still counts as granting access if one of them
#: is the only box ticked, as it always did.
HIDDEN_COLUMNS = frozenset({"favorite"})

# Save commits a new entry and Update commits a change to a saved one. Both
# columns are nullable, and an unset one follows the right it commits: every role
# saved before they meant anything stored a value nothing had read, and reading
# those now would have stopped people saving. The editor writes True or False.
# Upload is nullable for the same reason: unset, whoever could add or edit could
# also attach, and still can.
FOLLOWS = {"save": ("add",), "update": ("edit",), "upload": ("add", "edit")}

#: The Send buttons on registers, a column per channel. Each listed screen has
#: its own tick; unset, it follows Add on that channel's Transaction Send screen,
#: which is what governed every register before. ``screens`` maps the tab to the
#: document module its Send button posts.
#:
#: To give a register an SMS button: list it under "sms" here, and show the
#: button when ``user_can(request.user, <tab>, "sms")``. The matrix column, the
#: fallback and the server check on sending come with it.
SEND_COLUMNS = {
    "whatsapp": {
        "sender_tab": "whatsapp_transaction",
        "screens": {
            "bird_sale_list": "bird_sale",
            "bird_sale_receipt_list": "bird_receipt",
            "chick_sale_list": "sales",
            "chick_sale_receipt_list": "chick_receipt",
            "delivery_challan_list": "dispatch",
        },
    },
    "sms": {"sender_tab": "sms_transaction", "screens": {}},
}

#: Screens that take files: attachments, photos, documents and bulk imports.
#: The Upload tick is offered on these.
UPLOAD_TABS = frozenset("""
    bird_sale_list bird_sale_receipt_list branch_farm branch_template broiler_disease
    broiler_line chick_sale_list chick_sale_receipt_list chicks_placement_list
    chicks_purchase_list coa
    company_profile credit_note_list customer customer_credit_note_list
    customer_debit_note_list daily_entry_list daily_entry_single_list debit_note_list
    delivery_challan_list egg_grading_list egg_purchase_list employee_attendance
    employee_leave_details employee_list farm_location_capture_list
    farmer_farm_setup_request_list farmer_gc_payment farmer_group gc_settlement
    general_purchase_list hatch_entry_list hatchery_list hatchery_master_list supplier
    inventory_adjustment_list
    item_price_list items medicine_entry_list medicine_transfer_list payment_list
    petty_expense_list sales_invoice_list sales_price_master sales_receipt_list
    send_notification stock_issue_list stock_receive_list stock_transfer_list
    supervisor_template bank_cash transfer_charge_list tray_set_list vouchers
""".split()) | frozenset(
    "layer_%s_list" % key for key in (
        "daily_record feed_consumption weight_record health_event egg_collection "
        "egg_grading egg_inspection egg_packing egg_transfer stock_verification "
        "chick_receipt placement bird_transfer flock_closure flock_expense egg_sale "
        "egg_sale_return customer_receipt bird_sale sales_order egg_dispatch farm"
    ).split())

#: Attachment addresses that no screen claims. Their views check Add and Edit;
#: a file sent to one needs Upload as well.
_ATTACHMENT_URLS = {
    "daily_entry_attachments": ("daily_entry_list", "daily_entry_single_list"),
    "medicine_entry_attachments": ("medicine_entry_list",),
    "bird_sale_photos": ("bird_sale_list",),
    "bird_sale_receipt_attachments": ("bird_sale_receipt_list",),
    "farmer_farm_setup_request_attachments": ("farmer_farm_setup_request_list",),
    "farmer_gc_payment_attachments": ("farmer_gc_payment",),
    "gc_settlement_attachments": ("gc_settlement",),
    "hatchery_attachments": ("hatchery_list",),
    "company_profile_logo": ("company_profile",),
}
for _name in ("egg_purchase", "egg_grading", "tray_set", "hatch_entry", "chick_sale",
              "chick_sale_receipt", "delivery_challan", "stock_transfer",
              "medicine_transfer", "inventory_adjustment", "stock_issue",
              "stock_receive", "general_purchase", "chicks_purchase", "payment",
              "debit_note", "credit_note", "sales_invoice", "sales_receipt",
              "customer_debit_note", "customer_credit_note"):
    _ATTACHMENT_URLS["%s_attachments" % _name] = ("%s_list" % _name,)
# A chicks placement is a stock transfer, and its register attaches through the
# Stock Transfer address: either screen's Upload tick covers it.
_ATTACHMENT_URLS["stock_transfer_attachments"] = (
    "stock_transfer_list", "chicks_placement_list")

#: What each kind of write asks for, all of it.
WRITE_RIGHTS = {
    "create": ("add", "save"),
    "change": ("edit", "update"),
    "delete": ("delete",),
}


# Module (navbar dropdown) -> list of sections; each section -> list of tabs.
# tab = (code / url-name, human label). `extra_urls` (optional 3rd item) lists
# additional url-names that belong to the same tab so the view-guard treats
# e.g. a create/edit page as part of its parent tab.
MODULE_REGISTRY = [
    {
        "nav": "broiler",
        "label": "Broiler",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("farmer_group", "Farmer Group", ("farmer_group_list",)),
                    ("region", "Region", ("region_list",)),
                    ("branch_template", "Branch", ("branch_list",)),
                    ("supervisor_template", "Supervisor", ("supervisor_list",)),
                    ("broiler_line", "Broiler Line", ("broiler_line_list",)),
                    ("branch_farm", "Broiler Farm",
                     ("broiler_farm_list", "broiler_farm_detail",
                      "farmer_list", "farmer_detail", "farmer_duplicate_check",
                      "farmer_next_code",
                      "farmer_toggle_active", "farmers_bulk_status",
                      "broiler_farm_toggle_active", "broiler_farm_next_code",
                      "farms_bulk_supervisor")),
                    ("broiler_farm_shed", "Broiler Farm Shed",
                     ("broiler_farm_shed_list",)),
                    ("broiler_batch", "Broiler Batch", ("broiler_batch_list",)),
                    ("feed_phase_master_list", "Feed Phase Master",
                     ("feed_phase_master_api_list",)),
                    ("broiler_disease", "Broiler Disease"),
                ],
            },
            {
                "label": "Growing Charges",
                "tabs": [
                    ("growing_charge", "Growing Charges Master", ("growing_charge_list",)),
                    ("bird_category", "Bird Category", ("bird_category_list",)),
                    ("breed", "Breed", ("breed_list",)),
                    ("breed_standard", "Breed Standard", ("breed_standard_list",)),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("daily_entry_list", "Daily Entry",
                     ("daily_entry_api_list", "daily_entry_api",
                      "daily_entry_farm_lookup")),
                    ("medicine_entry_list", "Medicine Vaccine Consumption"),
                    ("daily_entry_single_list", "Single Batch Daily Entry"),
                    ("bird_sale_list", "Bird Sale",
                     ("bird_sale_api_list", "bird_sale_api")),
                    ("ready_bird_lifting_list", "Ready Bird Lifting"),
                    ("bird_sale_receipt_list", "Bird Receipt"),
                    ("chicks_placement_list", "Chicks Placement"),
                    ("farm_location_capture_list", "Farm Geo Positioning & Photos",
                     ("farm_location_capture_api", "farm_capture_file_delete",
                      "farm_location_capture_complete")),
                    ("farmer_farm_setup_request_list", "New Farm Setup Request",
                     ("farmer_farm_setup_request_add", "farmer_farm_setup_request_edit",
                      "farmer_farm_setup_request_api", "farmer_farm_setup_request_api_detail",
                      "farmer_farm_setup_request_approve", "farmer_farm_setup_request_reject")),
                ],
            },
            {
                "label": "Farmer GC & Payment",
                "tabs": [
                    ("gc_settlement", "Farmer Rearing Charges", ("gc_settlement_list",)),
                    ("farmer_gc_payment", "GC Payment",
                     ("farmer_gc_payment_api", "farmer_gc_payment_add",
                      "farmer_gc_payment_edit", "farmer_gc_payment_delete",
                      "farmer_gc_payment_batches", "farmer_gc_payment_gc_amount")),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("farmer_farm_report", "Farmer & Farm Report"),
                    ("broiler_batch_report", "Batch History Report"),
                    ("production_pl_report", "Production Profit & Loss"),
                    ("production_cost_report", "Production Cost Report"),
                    ("chicks_placement_report", "Chicks Placement Report"),
                    ("feed_dispatch_stock_report", "Feed Dispatch & Stock Report"),
                    ("live_flock_summary_report", "Live Flock Summary Report"),
                    ("day_record_report", "Day Record Report"),
                    ("farm_detailed_daily_entry_report", "Detailed Daily Entry Report"),
                    ("lifting_report", "Lifting Report"),
                    ("activity_log", "Recent Activity Log", ("activity_log_api",)),
                    ("batch_wise_feed_scheduling_report", "Batch wise Feed Scheduling Report"),
                    ("broiler_batch_daily_card_report", "Batch Daily Card Report"),
                    ("gc_realization_report", "GC Realization Report",
                     ("gc_realization_medicine_cost_save",)),
                    ("farmer_ledger_report", "Farmer Ledger"),
                    ("farmer_reconciliation_report", "Farmer Reconciliation"),
                ],
            },
            {
                # Tools that work across the module's own masters rather than
                # maintaining one of them. The Map & Route Planner reads farms,
                # supervisors and batches and writes routes, so it belongs
                # beside the reports rather than among the masters.
                "label": "Utilities",
                "tabs": [
                    ("farm_map_planner", "Map & Route Planner",
                     ("farm_map_data", "farm_map_batch",
                      "farm_route_calculate", "farm_route_save")),
                    ("farm_distance_finder", "Farm Distance Finder",
                     ("farm_distance_farms", "farm_distance_search",
                      "farm_distance_reverse", "farm_distance_calculate",
                      "farm_distance_compare", "farm_distance_matrix",
                      "farm_distance_point_list", "farm_distance_point_create",
                      "farm_distance_point_edit", "farm_distance_point_delete")),
                    ("route_history", "Route History",
                     ("my_route_today",
                      "route_detail", "route_start_trip",
                      "route_check_in", "route_check_out",
                      "route_duplicate", "route_recalculate",
                      "route_update", "route_delete")),
                    ("route_reports", "Route & Visit Reports"),
                    ("visit_analytics", "Visit Analytics",
                     ("visit_analytics_data",)),
                ],
            },
        ],
    },
    {
        "nav": "hatchery",
        "label": "Hatchery",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("hatchery_master_list", "Hatchery Creation"),
                    ("setter_list", "Setter"),
                    ("hatcher_list", "Hatcher"),
                    ("expense_type_list", "Expense Type"),
                    ("hatchery_expense_list", "Hatchery Expense"),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("egg_purchase_list", "Egg Purchase"),
                    ("egg_grading_list", "Egg Grading"),
                    ("tray_set_list", "Tray Set"),
                    ("hatch_entry_list", "Hatch Entry"),
                    ("hatchery_list", "Hatch Register"),
                    ("delivery_challan_list", "Delivery Challan"),
                    ("chick_sale_list", "Chick Sale"),
                    ("chick_sale_receipt_list", "Chick Receipt"),
                ],
            },
            {
                "label": "Environmental Monitoring",
                "tabs": [
                    ("env_dashboard", "Dashboard"),
                    ("env_hub_list", "Hubs"),
                    ("env_sensor_list", "Sensors"),
                    ("env_alert_list", "Alerts"),
                    ("env_tapo_account", "Tapo Account"),
                    ("env_default_thresholds", "Default Thresholds"),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("egg_purchase_report", "Egg Purchase Report"),
                    ("incubation_report", "Incubation Report"),
                    ("hatchery_report", "Hatch Register Report"),
                    ("delivery_challan_report", "Delivery Challan Report"),
                    ("chick_sale_report", "Chick Sale Report"),
                ],
            },
        ],
    },
    {
        "nav": "purchase",
        "label": "Purchase",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("vendor_groups", "Vendor Groups"),
                    ("tax_master", "Tax Master"),
                    ("supplier", "Supplier"),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("general_purchase_list", "General Purchase"),
                    ("chicks_purchase_list", "Chicks Purchase", ("chicks_purchase_api_list",)),
                    ("payment_list", "Payment", ("payment_api_list",)),
                    ("debit_note_list", "Debit Note", ("debit_note_api_list",)),
                    ("credit_note_list", "Credit Note", ("credit_note_api_list",)),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("purchase_report", "Purchase Report"),
                    ("supplier_ledger", "Supplier Ledger"),
                    ("supplier_balance", "Supplier Balance"),
                    ("supplier_list_report", "Supplier List"),
                ],
            },
        ],
    },
    {
        "nav": "sales",
        "label": "Sales",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("customer_groups", "Customer Groups"),
                    ("customer", "Customer"),
                    ("sales_price_master", "Price Master"),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("sales_invoice_list", "Sales Invoice", ("sales_invoice_api_list",)),
                    ("sales_receipt_list", "Sales Receipt", ("sales_receipt_api_list",)),
                    ("customer_debit_note_list", "Customer Debit Note", ("customer_debit_note_api_list",)),
                    ("customer_credit_note_list", "Customer Credit Note", ("customer_credit_note_api_list",)),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("customer_ledger", "Customer Ledger"),
                    ("customer_balance", "Customer Balance"),
                    ("customer_receipt_report", "Customer Receipt Report"),
                    ("customer_list_report", "Customer List"),
                ],
            },
        ],
    },
    {
        "nav": "account",
        "label": "Account",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("fin_year", "Financial Year"),
                    ("coa", "Chart of Accounts", (
                        "api_coa_list", "api_coa_tree", "api_coa_search",
                        "api_coa_templates", "api_coa_generate", "api_coa_import",
                        "api_coa_import_template",
                        "api_coa_export", "api_coa_opening_balance", "api_coa_audit",
                        "api_coa_detail", "chart_of_accounts_list",
                    )),
                    ("bank_cash", "Bank / Cash Masters", (
                        "bank_cash_master_list",
                    )),
                    ("payment_mode", "Payment Mode Master", (
                        "payment_mode_add", "payment_mode_edit",
                        "payment_mode_master_list", "payment_mode_master_create",
                        "payment_mode_master_update", "payment_mode_master_delete",
                    )),
                    ("organization_centre", "Organization Centre", (
                        "organization_centre_master_list", "organization_centre_tree", "organization_centre_children",
                        "organization_centre_parent", "organization_centre_toggle_lock", "organization_centre_approve",
                        "organization_centre_export_excel", "organization_centre_duplicate",
                    )),
                    ("organization_centre_mapping", "Organization Centre Mapping", (
                        "organization_centre_mapping_data",
                    )),
                    ("company_profile", "Company Profile"),
                    ("terms", "Terms & Conditions"),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("vouchers", "Journal Vouchers", (
                        "api_voucher_list", "api_voucher_cards",
                        "api_voucher_detail", "api_voucher_post",
                        "api_voucher_cancel", "api_trial_balance",
                        "api_voucher_attach", "api_voucher_detach",
                    )),
                    ("petty_expense_list", "Petty Expense", (
                        "petty_expense_add", "petty_expense_edit",
                        "api_petty_expense_rows", "api_petty_expense_create",
                        "api_petty_expense_category",
                        "api_petty_expense_detail", "api_petty_expense_save",
                        "api_petty_expense_post", "api_petty_expense_cancel",
                        "api_petty_expense_delete",
                        "api_petty_expense_attach", "api_petty_expense_detach",
                        "api_bank_cash_balance", "api_petty_cash_replenish",
                    )),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("petty_expense_report", "Petty Expense Report",
                     ("api_petty_expense_report",)),
                    ("petty_cash_statement", "Petty Cash Statement",
                     ("api_petty_cash_statement",)),
                    ("ledger_report", "Account Ledger", (
                        "api_coa_ledger",
                    )),
                    ("profit_loss_report", "Profit & Loss", (
                        "api_profit_loss",
                    )),
                    ("balance_sheet_report", "Balance Sheet", (
                        "api_balance_sheet",
                    )),
                    ("cost_center_report", "Cost Center Report", (
                        "api_cost_center_report",
                    )),
                    ("journal_voucher_report", "Journal Voucher Report"),
                    ("branch_summary_report", "Branch Summary Report", (
                        "api_branch_summary_report",
                    )),
                ],
            },
        ],
    },
    {
        "nav": "inventory",
        "label": "Inventory",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("item_category", "Item Category"),
                    ("items", "Items"),
                    ("item_price_list", "Item Price List"),
                    ("sector", "Sector"),
                    ("unit_of_measurement", "Unit of Measurement"),
                    ("warehouse", "Office"),
                    ("warehouse_mapping", "Office Mapping"),
                    ("linked_tree", "Linked Tree"),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("stock_transfer_list", "Stock Transfer",
                     ("stock_transfer_api_list", "stock_transfer_api",
                      "stock_transfer_farm_batches", "stock_transfer_item_lookup",
                      "stock_transfer_stock_lookup")),
                    ("medicine_transfer_list", "Medicine Vaccine Transfer"),
                    ("inventory_adjustment_list", "Inventory Adjustment"),
                    ("stock_issue_list", "Stock Issued"),
                    ("stock_receive_list", "Stock Received"),
                    ("transfer_charge_list", "Transfer Charges",
                     ("transfer_charge_add", "transfer_charge_api_list", "transfer_charge_api",
                      "transfer_charge_stock_transfer_lookup", "transfer_charge_allocate_preview",
                      "transfer_charge_post", "transfer_charge_cancel", "transfer_charge_attachments",
                      "transfer_charge_attachment_delete")),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("stock_transfer_report", "Inventory Stock Transfer Report"),
                    ("transfer_charges_report", "Transfer Charges Report",
                     ("transfer_charges_report_data",)),
                    ("item_ledger_report", "Item Ledger Report"),
                    ("stock_report", "Stock Report"),
                    ("item_summary_report", "Item Summary Report"),
                    ("inventory_received_report", "Inventory Received Report"),
                    ("inventory_issued_report", "Inventory Issued Report"),
                    ("inventory_adjustment_report", "Inventory Adjustment Report"),
                    ("negative_stock_report", "Negative Stock Check"),
                ],
            },
        ],
    },
    {
        "nav": "hr",
        "label": "Human Resource",
        "sections": [
            {
                "label": "Employee Management",
                "tabs": [
                    ("employee_list", "Employee List"),
                    ("employee_group", "Employee Group", (
                        "employee_group_list", "employee_group_detail",
                    )),
                    ("designation", "Designation", (
                        "designation_list", "designation_detail",
                    )),
                ],
            },
            {
                "label": "Attendance",
                "tabs": [
                    ("self_attendance", "My Attendance", (
                        "self_attendance_check_in", "self_attendance_check_out",
                        "self_attendance_location_blocked",
                    )),
                    ("team_attendance", "Team Attendance"),
                    ("daily_attendance", "Daily Attendance", ("save_attendance",)),
                    ("mark_attendance", "Mark Attendance"),
                    ("leave_employee", "Leave Placed", (
                        "leave_calendar_holidays",
                    )),
                    ("employee_leave_details", "Leave Details"),
                    ("leave_type", "Leave Type", (
                        "leave_type_list", "leave_type_detail",
                        "leave_type_create", "leave_type_update",
                        "leave_type_delete",
                    )),
                    ("employee_attendance", "Attendance"),
                ],
            },
            {
                "label": "Payroll",
                "tabs": [
                    ("payroll", "Payroll", (
                        "payslip", "payroll_run_all",
                        "payroll_period_lock", "payroll_period_status",
                    )),
                    ("employee_payment_list", "Employee Payment", (
                        "employee_payment_add", "employee_payment_edit",
                        "employee_payment_delete", "employee_payment_api_list",
                    )),
                    ("employee_advance_list", "Employee Advance", (
                        "employee_advance_add", "employee_advance_edit",
                        "employee_advance_delete", "employee_advance_api_list",
                    )),
                    ("salary_component", "Salary Component", (
                        "salary_component_list", "salary_component_detail",
                        "salary_component_create", "salary_component_update",
                        "salary_component_delete",
                    )),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("hr_attendance_report", "Attendance Register"),
                    ("hr_leave_report", "Leave Register"),
                    ("hr_payroll_report", "Payroll Register"),
                    ("hr_employee_report", "Employee Master"),
                ],
            },
            {
                # Renamed from "Employee Tracking". section_key() derives the
                # template key from this label, so the nav guard in
                # main_top_navbar.html uses 'hr_employee_trip_and_route'.
                "label": "Employee Trip And Route",
                "tabs": [
                    ("tracking_dashboard", "Live Dashboard", (
                        "api_tracking_live", "api_tracking_sync_now",
                        "api_tracking_punch_status",
                    )),
                    ("tracking_attendance", "Attendance Map", (
                        "api_tracking_attendance", "api_tracking_attendance_approve",
                    )),
                    ("tracking_visits", "Customer Visits", (
                        "api_tracking_visits", "api_tracking_visit_link",
                    )),
                    ("tracking_expenses", "Expense Claims", (
                        "api_tracking_expenses",
                    )),
                    ("supervisor_trip_report", "Supervisor Daily Trip"),
                    ("tracking_routes", "Route History", (
                        "api_tracking_route",
                    )),
                    ("tracking_reports", "Travelling/Route Reports", (
                        "api_tracking_reports",
                    )),
                    ("tracking_geofences", "Geofences", (
                        "api_tracking_geofences",
                    )),
                    ("tracking_alerts", "Tracking Alerts", (
                        "api_tracking_alerts",
                    )),
                    ("tracking_app_tracking", "App Tracking", (
                        "api_tracking_app_tracking",
                    )),
                    ("tracking_settings", "Tracking Settings", (
                        "api_tracking_settings", "api_tracking_providers",
                        "api_tracking_provider_test", "api_tracking_mappings",
                    )),
                ],
            },
        ],
    },
    {
        "nav": "change_requests",
        "label": "Change Requests",
        "sections": [
            {
                "label": "Requests",
                "tabs": [
                    ("change_requests", "Change Requests", ("change_request_api_list",)),
                ],
            },
        ],
    },
    {
        "nav": "user",
        "label": "User",
        "sections": [
            {
                "label": "User Management",
                "tabs": [
                    ("create_user", "Create User"),
                    ("user_groups", "User Access Groups", ("role_data_scope",)),
                    ("dashboard_access", "Dashboard Access",
                     ("dashboard_access_form", "dashboard_access_preview")),
                    ("mobile_access", "Mobile Access",
                     ("mobile_access_form", "mobile_access_preview")),
                    ("employee_access", "Employee Organization Access",
                     ("employee_access_row", "employee_access_info",
                      "employee_access_delete")),
                    ("offline_sync_monitor", "Offline Sync Monitor"),
                    ("daily_entry_geofence", "GPS Restriction",
                     ("daily_entry_geofence_audit",)),
                    ("assign_groups", "Assign Groups"),
                    ("user_analytics", "User Analytics"),
                    ("user_attendance", "User Attendance"),
                    ("duplicate_analyser", "Duplicate Entries", ("duplicate_record", "duplicate_dismiss", "duplicate_undo")),
                    ("picklists", "Picklists"),
                    ("field_bindings", "Field Bindings"),
                ],
            },
            {
                "label": "Security & Access",
                "tabs": [
                    ("signed_in_devices", "Signed-in Devices"),
                    ("sign_in_rules", "Sign-in Rules"),
                    ("device_policy", "Device Policy"),
                ],
            },
        ],
    },
    {
        "nav": "notifications",
        "label": "Messaging",
        "sections": [
            {
                "label": "Master",
                "tabs": [
                    ("sms_templates", "SMS Templates"),
                    ("sms_settings", "SMS Settings", ("sms_settings_test",)),
                    ("whatsapp_templates", "WhatsApp Templates"),
                    ("whatsapp_settings", "WhatsApp Settings", ("whatsapp_settings_test",)),
                ],
            },
            {
                "label": "Transactions",
                "tabs": [
                    ("sms_transaction", "SMS Transaction", ("sms_transaction_source",)),
                    # The two lookups behind a register's Send button are not listed
                    # here: they answer to may_send_document (a register's own
                    # WhatsApp tick, or Add on this screen), and holding this screen's
                    # View as well made the button fail for a role that had only the tick.
                    ("whatsapp_transaction", "WhatsApp Transaction",
                     ("whatsapp_transaction_source",)),
                    ("notification_transaction", "Transaction Messaging"),
                    ("whatsapp_conversations", "WhatsApp Conversations"),
                ],
            },
            {
                "label": "Reports",
                "tabs": [
                    ("sms_history", "SMS History"),
                    ("whatsapp_history", "WhatsApp History"),
                ],
            },
        ],
    },
    {
        # Business alerts. Only the administrative screens are matrix-controlled;
        # the notification centre, the detail page and preferences are in
        # PUBLIC_URL_NAMES because every user reads their own alerts regardless
        # of which modules they can open.
        "nav": "alerts",
        "label": "Alerts",
        "sections": [
            {
                "label": "Configuration",
                "tabs": [
                    ("alert_rule_list", "Alert Configuration",
                     ("alert_rule_create", "alert_rule_edit",
                      "alert_rule_delete")),
                    # Its own tab, not an extra URL of the one above: an extra
                    # URL grants the right but renders no nav entry, so the
                    # page existed with no way to reach it.
                    #
                    # Its own extras, though, are right: the recipient lookup,
                    # the draft editor, the sent record and the cancel are all
                    # the same page's surface and none of them is a menu entry.
                    # They also do not follow the derive_tab naming convention,
                    # so without listing them here they would be refused as
                    # unmapped once enforcement is on.
                    ("send_notification", "Send Notification",
                     ("send_notification_recipients", "outgoing_edit",
                      "outgoing_detail", "outgoing_cancel")),
                    ("alert_catalog", "Alert Catalogue"),
                ],
            },
        ],
    },
]

# The Layer module is a separate app that declares its own tabs; they are slotted
# in directly after Hatchery so the navbar and sidebar read in business order.
from layer import registry as _layer_registry  # noqa: E402  (pure data, no models)

MODULE_REGISTRY.insert(
    next(i for i, m in enumerate(MODULE_REGISTRY) if m["nav"] == "hatchery") + 1,
    _layer_registry.MODULE,
)


def iter_tabs():
    """Yield ``(nav, section_label, code, label, extra_urls)`` for every tab."""
    for module in MODULE_REGISTRY:
        for section in module["sections"]:
            for tab in section["tabs"]:
                code, label = tab[0], tab[1]
                extra_urls = tab[2] if len(tab) > 2 else ()
                yield module["nav"], section["label"], code, label, extra_urls


# Url-names that stay reachable for every signed-in user, whatever their
# matrix says. These are the pages someone needs in order to be a user at all —
# signing in and out, the landing page, their own profile and password — plus
# the dashboard's own endpoints, which do their own per-tab filtering and would
# otherwise need a tab of their own just to exist.
PUBLIC_URL_NAMES = {
    "login", "logout", "home", "dashboard", "forgot_password",
    "update_password", "reset_password", "user_profile",
    "global_search_api", "dashboard_widgets_api",
    # The backup notice every page asks for. The backup page itself is for
    # superusers only, which it checks for itself.
    "data_backup_status",
    # The alert bell and its centre. Every page polls the unread count and any
    # user may read their own notifications, so these belong to no module's
    # tab. Leaving the rest unmapped also created a loop: opening the centre
    # hit alert-list, which recorded an audit row, which raised an alert, which
    # appeared in the centre you were reading.
    "alert-unread-count", "alert_center",
    "alert-list", "alert-detail", "alert-mark-read", "alert-mark-all-read",
    "auditlog-list", "auditlog-detail",
    # The business-alert bell, centre and preferences. Same reasoning as the
    # audit bell above: every page polls the unread count, and any user may
    # read the notifications addressed to them and set their own preferences —
    # none of that belongs to a module's tab. The API is scoped per user by
    # alerthub.scoping, so "public" here means "no tab owns it", not "open".
    "notification-list", "notification-detail",
    "notification-unread-count", "notification-mark-read",
    "notification-mark-all-read", "notification-summary", "notification-recent",
    "preference-list", "preference-detail",
    "notification_center", "notification_detail", "notification_history",
    "preferences",
    # Cascade pickers shared by forms across several modules, so they belong to
    # no single tab. They return scoped data instead — see the broiler views.
    "get_branches_by_region", "get_lines_by_branch", "get_supervisors",
    # The Transaction History report, opened from a list page's icon — meant
    # to be visible to anyone logged in regardless of whether their group can
    # see that page itself, since it is a read-only audit trail, not a
    # module privilege.
    "stock_transfer_transaction_history", "petty_expense_transaction_history",
    "voucher_transaction_history",
}

# All tab codes (url-names) that participate in the matrix.
ALL_TAB_CODES = {code for _nav, _s, code, _l, _e in iter_tabs()}

# navbar key -> set of tab codes underneath it (for hiding a whole dropdown).
NAV_GROUPS = {}
for _nav, _s, _code, _l, _e in iter_tabs():
    NAV_GROUPS.setdefault(_nav, set()).add(_code)

def section_key(nav, label):
    """Template-safe key for a section, e.g. ('hatchery','Environmental Monitoring')
    -> 'hatchery_environmental_monitoring'. Lets templates use plain dot-lookup
    (`{{ section_url.hatchery_transactions }}`) with no custom filter needed."""
    slug = (
        label.lower().replace("&", "and").replace("/", " ").replace("  ", " ").strip()
    )
    slug = "_".join(slug.split())
    return f"{nav}_{slug}"


# section-key -> set of tab codes (for hiding a section link inside a dropdown,
# e.g. hiding "Master" while still showing "Transactions").
SECTION_GROUPS = {}
for _nav, _s, _code, _l, _e in iter_tabs():
    SECTION_GROUPS.setdefault(section_key(_nav, _s), set()).add(_code)

# section-key -> ORDERED list of tab codes (registry order). Used to point a
# section's navbar link at the first tab the user actually has access to, so a
# partial grant (e.g. only "Hatch Register") doesn't land on a locked page.
SECTION_TABS = {}
for _module in MODULE_REGISTRY:
    for _section in _module["sections"]:
        SECTION_TABS[section_key(_module["nav"], _section["label"])] = [
            _t[0] for _t in _section["tabs"]
        ]

# Map every url-name (primary + extras) back to its owning tab code, so the
# view-guard can resolve the current request to a permission row. Url-names not
# present here are treated as unrestricted (open) to avoid accidental lockouts.
URLNAME_TO_TAB = {}
for _nav, _s, _code, _l, _extra in iter_tabs():
    URLNAME_TO_TAB[_code] = _code
    for _u in _extra:
        URLNAME_TO_TAB[_u] = _code

#: Asking for a change to a locked record is what someone without Edit does, so
#: the address needs the screen's View right and no more: opening the form and
#: sending the proposal.  Until these were named, any login could do both on any
#: record its limits reached, whatever its role gave on the screen.
REQUEST_CHANGE_URLS = {
    _base + "_request_change": _base + "_list"
    for _base in (
        "bird_sale", "bird_sale_receipt", "chick_sale", "chick_sale_receipt",
        "chicks_purchase", "credit_note", "customer_credit_note",
        "customer_debit_note", "daily_entry", "daily_entry_single", "debit_note",
        "delivery_challan", "egg_grading", "egg_purchase",
        "farm_location_capture", "general_purchase", "hatch_entry", "hatchery",
        "payment", "sales_invoice", "sales_receipt", "tray_set")
}
URLNAME_TO_TAB.update(REQUEST_CHANGE_URLS)


#: Endpoints that two tabs share. Daily Entry and Single Batch Daily Entry are
#: two screens over the same records, saved and read through the same urls, so
#: holding either tab is what entitles. The right asked for follows the request:
#: reading needs view, and add, edit and delete each need their own tick.
#: Without this the urls answered to the Daily Entry tab alone, and any right on
#: it -- view included -- was enough to write.
_DAILY_ENTRY_TABS = ("daily_entry_list", "daily_entry_single_list")
SHARED_TAB_URLS = {
    url_name: _DAILY_ENTRY_TABS
    for url_name in (
        "daily_entry_api_list", "daily_entry_api", "daily_entry_group_delete",
        "daily_entry_farm_lookup", "daily_entry_stock_lookup",
    )
}

#: The matrix action a request method stands for on those endpoints.
METHOD_ACTIONS = {"POST": "add", "PUT": "edit", "PATCH": "edit", "DELETE": "delete"}


#: Master feeds any signed-in user may *read*.
#:
#: A master's JSON endpoints are registered under that master's tab, so a user
#: granted Daily Entry but not Broiler Farm was refused ``branch_list`` — and
#: the branch picker on the transaction they *had* been granted came back
#: empty. Being allowed to record a day's figures has to imply being allowed to
#: read the farms and branches the form asks you to choose between; needing the
#: master tab as well means every transaction user is also given the master,
#: which is the opposite of least privilege.
#:
#: Read only. Safe methods pass; creating, editing or deleting a master still
#: needs that master's own rights. And reading is still *scoped* — this decides
#: whether the endpoint answers, not what it answers with.
#: Masters any signed-in user may *read*, because a transaction cannot be
#: filled in without them.
#:
#: Listed one by one on purpose. "Every tab in a Master section" is the tempting
#: rule and it is far too wide — it would hand the SMS gateway settings, the
#: chart of accounts, the bank and cash accounts and the price masters to
#: anyone with a login. A permission rule has to be readable to be reviewed,
#: so this is the reading.
#:
#: What is here is organizational scaffolding: where a thing happened and what
#: it was. Farms, sheds, batches, branches, supervisors, warehouses, items and
#: their units — the answers a transaction form makes you choose between.
#:
#: What is deliberately absent stays behind its own tab: bank_cash, coa,
#: fin_year, payment_mode, tax_master, terms, company_profile, the price
#: masters, sms_settings and sms_templates. Parties (customer, supplier) are
#: out too — they carry contact and credit terms, and no reported case needs
#: them yet. Add to this list when a real form is found to need one, not in
#: advance.
MASTER_REFERENCE_TABS = {
    # Broiler organisation
    "region", "branch_template", "broiler_line", "supervisor_template",
    "branch_farm", "broiler_farm_shed", "broiler_batch", "farmer_group",
    "broiler_disease", "feed_phase_master_list",
    # Where stock sits, and what it is
    "warehouse", "warehouse_mapping", "sector", "organization_centre",
    "organization_centre_mapping", "item_category", "items",
    "unit_of_measurement",
    # Hatchery equipment, for the hatchery transactions
    "hatchery_master_list", "hatcher_list", "setter_list",
}

#: The same masters' JSON endpoints, for the web middleware. Derived from the
#: tab list so the two gates cannot drift apart.
MASTER_REFERENCE_URLS = {
    _u
    for _nav, _section, _code, _l, _extra in iter_tabs()
    if _code in MASTER_REFERENCE_TABS
    for _u in _extra
}

#: Parties and ledgers a transaction reads to fill its own pickers.
#:
#: A second, narrower rule for the masters the set above deliberately excludes.
#: The difference is who it opens them to: MASTER_REFERENCE_TABS opens a read to
#: *anyone with a login*, which is why parties are not in it and must not be
#: added — they carry contact details, credit terms and, for employees, salary
#: and bank accounts. This opens the read only to a user who holds one of the
#: transaction tabs that actually asks for the picker, and only to the identity
#: columns (``api.serializers.PICKER_FIELDS``); the rows are still data-scoped.
#:
#: It exists because the phone asks a master endpoint for what the web hands
#: its own form through view context. The web page is already right: a user
#: with Bird Sale and not the Customer master sees the customers they are
#: scoped to, because holding the transaction is what entitles them. This is
#: that same entitlement, spelled out for the API gate.
#:
#: master tab -> the transaction tabs that need it as a picker. Listed one by
#: one, for the same reason the set above is: a permission rule has to be
#: readable to be reviewed. Add a pair when a real form is found to need it.
PICKER_MASTERS = {
    "customer": {
        "bird_sale_list", "sales_invoice_list", "sales_receipt_list",
        "ready_bird_lifting_list",
    },
    "supplier": {
        "egg_purchase_list", "general_purchase_list", "chicks_purchase_list",
        "payment_list", "egg_grading_list", "tray_set_list",
    },
    # Bird Sale's Lifting Supervisor is any active employee, not the broiler
    # Supervisor master; the trip sheet names a driver the same way.
    "employee_list": {
        "bird_sale_list", "supervisor_trip_report", "ready_bird_lifting_list",
        # A supervisor is picked from the employees, and a group is made of them.
        "supervisor_template", "employee_group",
    },
    "coa": {
        "egg_purchase_list", "general_purchase_list", "chicks_purchase_list",
        "vouchers",
    },
    # Not sensitive, but it belongs to the Growing Charges master and a batch
    # cannot be recorded without naming one.
    "breed": {
        "broiler_batch", "breed_standard",
    },
    # The rest of the drop-downs on the app's copies of the web forms.
    "terms": {"sales_invoice_list"},
    "company_profile": {"warehouse"},
    "bird_category": {"breed"},
    "egg_purchase_list": {"egg_grading_list"},
    "egg_grading_list": {"tray_set_list"},
}

#: The website's version of the same exception, by address rather than by
#: master: only the data a transaction's own page asks for. It is not
#: PICKER_MASTERS, because on the web that would open the master's own pages,
#: exports and records in full.
WEB_PICKER_URLS = {
    "api_coa_list": {"vouchers"},                        # journal.html
    "customer_shipping_address_list": {"sales_invoice_list"},
    "customer_shipping_address_detail": {"sales_invoice_list"},
}


def picker_read_allowed(user, tab, entitles=None) -> bool:
    """True when *tab* is a master this user may read to fill a picker.

    Read-only, and only ever consulted after the user's own rights on the tab
    have already said no.

    ``entitles`` is an extra test the entitling transaction must also pass. The
    phone passes its Mobile Access check there: the read is granted *because*
    the user holds a transaction that asks for it, so a transaction they cannot
    open on the phone must not be what unlocks the master on the phone.
    """
    needed_by = PICKER_MASTERS.get(tab)
    if not needed_by:
        return False
    return any(user_can(user, code, "view")
               and (entitles is None or entitles(code))
               for code in needed_by)


def web_picker_allowed(user, url_name) -> bool:
    """True when a page this user holds asks for the data at *url_name*."""
    return any(user_can(user, code, "view")
               for code in WEB_PICKER_URLS.get(url_name, ()))


# ---------------------------------------------------------------------------
# Action (create / edit / delete) url-name resolution
# ---------------------------------------------------------------------------
# Create/edit/delete pages have their own url-names (e.g. ``customer_add``,
# ``branch_edit``). Their base part does NOT always match the tab code
# (``item_category`` -> ``category_create``; ``branch_template`` ->
# ``branch_create``), so we map the base explicitly. The trailing verb maps to
# a matrix action. This lets the middleware guard the *action* (add/edit/delete)
# on the owning tab, not just "view".
_ACTION_SUFFIX = {
    "add": "add", "create": "add", "new": "add",
    "edit": "edit", "update": "edit",
    "delete": "delete", "remove": "delete",
}

# action-url base  ->  owning tab code
_ACTION_BASE_TO_TAB = {
    # Broiler
    "region": "region",
    "branch": "branch_template",
    "supervisor": "supervisor_template",
    "broiler_line": "broiler_line",
    "broiler_farm": "branch_farm",
    "broiler_batch": "broiler_batch",
    "growing_charge": "growing_charge",
    "gc_settlement": "gc_settlement",
    "farmer_ledger_report": "farmer_ledger_report",
    "supplier_list_report": "supplier_list_report",
    "customer_list_report": "customer_list_report",
    "farmer_reconciliation_report": "farmer_reconciliation_report",
    "farmer_gc_payment": "farmer_gc_payment",
    "breed": "breed",
    "breed_standard": "breed_standard",
    "broiler_disease": "broiler_disease",
    "farmer_group": "farmer_group",
    "bird_sale": "bird_sale_list",
    "ready_bird_lifting": "ready_bird_lifting_list",
    "bird_sale_receipt": "bird_sale_receipt_list",
    "chicks_placement": "chicks_placement_list",
    # Hatchery master
    "hatchery_master": "hatchery_master_list",
    "setter": "setter_list",
    "hatcher": "hatcher_list",
    "expense_type": "expense_type_list",
    "hatchery_expense": "hatchery_expense_list",
    # Hatchery transactions
    "hatchery": "hatchery_list",
    "egg_purchase": "egg_purchase_list",
    "egg_grading": "egg_grading_list",
    "tray_set": "tray_set_list",
    "hatch_entry": "hatch_entry_list",
    "chick_sale": "chick_sale_list",
    "delivery_challan": "delivery_challan_list",
    "general_purchase": "general_purchase_list",
    "chicks_purchase": "chicks_purchase_list",
    "payment": "payment_list",
    "daily_entry": "daily_entry_list",
    "medicine_entry": "medicine_entry_list",
    "daily_entry_single": "daily_entry_single_list",
    # Environmental monitoring
    "env_hub": "env_hub_list",
    "env_sensor": "env_sensor_list",
    # Purchase
    "supplier": "supplier",
    "vendor_group": "vendor_groups",
    "tax_master": "tax_master",
    # Sales
    "customer": "customer",
    "customer_group": "customer_groups",
    "sales_price": "sales_price_master",
    # Account
    "dashboard_access": "dashboard_access",
    "mobile_access": "mobile_access",
    "farmer": "branch_farm",
    "broiler_farm_shed": "broiler_farm_shed",
    "chart_of_accounts": "coa",
    "financial_year": "fin_year",
    "terms_conditions": "terms",
    "bank_cash_master": "bank_cash",
    "payment_mode_master": "payment_mode",
    "organization_centre_master": "organization_centre",
    # Inventory
    "category": "item_category",
    "item": "items",
    "item_price_list": "item_price_list",
    "warehouse": "warehouse",
    "sector": "sector",
    "uom": "unit_of_measurement",
    "stock_transfer": "stock_transfer_list",
    "medicine_transfer": "medicine_transfer_list",
    "inventory_adjustment": "inventory_adjustment_list",
    "stock_issue": "stock_issue_list",
    "stock_receive": "stock_receive_list",
    # HR
    "designation": "designation",
    # Picklist Master
    "picklist": "picklists",
    "picklist_value": "picklists",
    "field_binding": "field_bindings",
}


# Explicit overrides for url-names that don't follow the "<base>_<verb>" shape
# (e.g. HR pages are verb-first: ``delete_employee``, ``edit_employee``). Maps a
# url-name directly to (tab_code, action). ``edit_employee`` doubles as the
# read-only detail page, so it is guarded as "view".
_ACTION_URL_OVERRIDES = {
    # The Broiler Farm page's mutations. Named for the record they change
    # ("farmer_...", "farms_...") rather than for the tab, so derive_tab cannot
    # reach them from the name alone — they are spelled out instead of renamed,
    # because the names are what the page's JS already calls.
    "farmer_toggle_active": ("branch_farm", "edit"),
    "broiler_farm_toggle_active": ("branch_farm", "edit"),
    "broiler_farm_next_code": ("branch_farm", "view"),
    "farmers_bulk_status": ("branch_farm", "edit"),
    "farms_bulk_supervisor": ("branch_farm", "edit"),
    "farmer_duplicate_check": ("branch_farm", "view"),
    # Check in/out are what having the page at all is for — gated the same
    # as opening it, not as a separate edit right.
    "self_attendance_check_in": ("self_attendance", "view"),
    "self_attendance_check_out": ("self_attendance", "view"),
    "self_attendance_location_blocked": ("self_attendance", "view"),
    "self_attendance_timesheet_csv": ("self_attendance", "view"),
    "daily_attendance_delete": ("daily_attendance", "delete"),
    # Submits the Mark Attendance grid — gated on that page's edit right,
    # not daily_attendance's view. Unmapped, this fell through to
    # URLNAME_TO_TAB (mark_attendance -> view), so anyone who could merely
    # see the page could also write attendance for every employee on it.
    "save_attendance": ("mark_attendance", "edit"),
    "team_attendance_delete": ("team_attendance", "delete"),
    # Keep both / Undo on Duplicate Entries hide or restore a group for
    # everybody, so they are edits of that page rather than views of it.
    "duplicate_dismiss": ("duplicate_analyser", "edit"),
    "duplicate_undo": ("duplicate_analyser", "edit"),
    "farmer_next_code": ("branch_farm", "view"),
    "create_new_employee": ("employee_list", "add"),
    "edit_employee": ("employee_list", "view"),
    "delete_employee": ("employee_list", "delete"),
    "relieve_employee": ("employee_list", "edit"),
}

# Layer module: its add/edit/delete bases and non-conforming endpoints.
_ACTION_BASE_TO_TAB.update(_layer_registry.ACTION_BASES)
_ACTION_URL_OVERRIDES.update(_layer_registry.URL_OVERRIDES)

# Message templates. Their url names are singular and the tabs plural, so
# neither rule reached them and any signed-in user could change them. The list
# address is here too: the same view creates a template when posted to.
for _channel in ("sms", "whatsapp"):
    _tab = "%s_templates" % _channel
    _ACTION_BASE_TO_TAB["%s_template" % _channel] = _tab
    _ACTION_URL_OVERRIDES["%s_template_list" % _channel] = (_tab, "view")
    _ACTION_URL_OVERRIDES["%s_template_toggle_active" % _channel] = (_tab, "edit")


# Suffixes an endpoint name carries when it is the data behind a tab, and the
# right each implies. Reads take the tab's view right; the two toggles and the
# bulk delete are mutations and take theirs.
_DERIVED_SUFFIXES = {
    "group_delete": "delete",
    "toggle_active": "edit",
    "toggle_lock": "edit",
    "save": "edit",
    "api_list": "view",
    "api": "view",
    "list": "view",
    "detail": "view",
    "lookup": "view",
    "source": "view",
    "data": "view",
    # The CRUD verbs too. _ACTION_BASE_TO_TAB already covers these for the
    # bases someone listed by hand; this catches the rest, which is most of
    # them, and keeps catching endpoints added later.
    "create": "add",
    "add": "add",
    "new": "add",
    "update": "edit",
    "edit": "edit",
    "delete": "delete",
    "remove": "delete",
}


def derive_tab(url_name):
    """``(tab, action)`` for an endpoint named after the tab it serves.

    Most of the unmapped URL surface is the JSON behind a page the matrix
    already governs, and it is named for that page — ``broiler_disease_list``,
    ``medicine_entry_api_list``, ``daily_entry_stock_lookup``. One rule reads
    all of them, and keeps reading endpoints added later that follow the same
    convention; the alternative was a hand-written list of 183 that would be out
    of date by the next feature.

    Deliberately strict: after stripping the suffix the remainder has to *be* a
    tab code (or a tab code with ``_list`` appended, which is how the
    transaction tabs are named). A near-miss maps to nothing rather than to the
    wrong tab, since a wrong mapping refuses what the web app allows.
    """
    if not url_name:
        return None
    for suffix, action in sorted(_DERIVED_SUFFIXES.items(), key=lambda kv: -len(kv[0])):
        if not url_name.endswith("_" + suffix):
            continue
        base = url_name[: -len(suffix) - 1]
        # Drop trailing words one at a time: daily_entry_stock -> daily_entry.
        while base:
            for candidate in (base, base + "_list"):
                if candidate in ALL_TAB_CODES:
                    return candidate, action
            if "_" not in base:
                break
            base = base.rsplit("_", 1)[0]
        return None
    return None


def resolve_action(url_name):
    """Return ``(tab_code, action)`` for a create/edit/delete url-name, else None."""
    if not url_name:
        return None
    if url_name in _ACTION_URL_OVERRIDES:
        return _ACTION_URL_OVERRIDES[url_name]
    if "_" not in url_name:
        return None
    base, suffix = url_name.rsplit("_", 1)
    action = _ACTION_SUFFIX.get(suffix)
    if not action:
        return None
    tab = _ACTION_BASE_TO_TAB.get(base)
    if not tab:
        return None
    return tab, action


# ---------------------------------------------------------------------------
# Runtime permission checks
# ---------------------------------------------------------------------------

def _user_is_unrestricted(user):
    """Superusers and members of any 'admin' access-profile bypass all checks."""
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    from .models import GroupAccessProfile
    return GroupAccessProfile.objects.filter(
        group__in=user.groups.all(), access_type="admin"
    ).exists()


def is_admin_role(group_id):
    """Whether this role is an Admin role, which skips the whole matrix."""
    from .models import GroupAccessProfile

    text = str(group_id or "")
    return text.isdigit() and GroupAccessProfile.objects.filter(
        group_id=int(text), access_type="admin").exists()


def admin_role_ids():
    from .models import GroupAccessProfile

    return set(GroupAccessProfile.objects.filter(access_type="admin")
               .values_list("group_id", flat=True))


def is_protected_account(user):
    """A superuser, or anyone holding an Admin role."""
    return user.is_superuser or user.groups.filter(
        access_profile__access_type="admin").exists()


def user_has_any_matrix_config(user):
    """True if the matrix has been applied to any of the user's groups.

    A group nobody has opened in the Web-Access editor is treated as *not yet
    configured*, and everything is allowed — that fail-open is what keeps
    pre-existing accounts working.

    "Configured" means either a saved tab-permission **or** an access profile.
    The profile matters: saving the editor calls get_or_create on it, so a group
    that was deliberately saved with nothing ticked has one. Counting only tab
    rows made that group look untouched and handed its members every tab — the
    opposite of what the person ticking nothing intended.
    """
    from .models import GroupAccessProfile, GroupTabPermission

    # A user switched to their own matrix is configured by that switch alone.
    # Without this the fail-open below would grant every tab at exactly the
    # moment an administrator narrowed someone to four of them.
    if uses_individual_permissions(user):
        return True
    groups = user.groups.all()
    return (GroupTabPermission.objects.filter(group__in=groups).exists()
            or GroupAccessProfile.objects.filter(group__in=groups).exists())


def _any_action_q():
    """Q matching a permission row that has *any* action ticked."""
    from django.db.models import Q
    q = Q()
    for a in ACTIONS:
        q |= Q(**{f"can_{a}": True})
    return q


def action_q(action):
    """Q matching a permission row that grants *action*."""
    from django.db.models import Q

    q = Q(**{f"can_{action}": True})
    for followed in FOLLOWS.get(action, ()):
        q |= Q(**{f"can_{action}__isnull": True, f"can_{followed}": True})
    return q


def row_grants(row, action, rows=()):
    """Whether one saved permission row grants *action*; for the editors.

    *rows* is every row of the same role or person: an unset Send tick follows
    the Transaction Send row among them.
    """
    value = getattr(row, f"can_{action}")
    if value is None and action in FOLLOWS:
        value = any(getattr(row, f"can_{followed}") for followed in FOLLOWS[action])
    elif value is None and action in SEND_COLUMNS:
        column = SEND_COLUMNS[action]
        value = row.tab_code in column["screens"] and any(
            other.tab_code == column["sender_tab"] and other.can_add for other in rows)
    return bool(value)


def action_applies(tab_code, action):
    """Whether the matrix offers this box on this screen."""
    if action in SEND_COLUMNS:
        return tab_code in SEND_COLUMNS[action]["screens"]
    if action == "upload":
        return tab_code in UPLOAD_TABS
    return True


def matrix_columns():
    """The columns to draw: a Send channel appears once a screen is listed."""
    return [a for a in ACTIONS
            if a not in HIDDEN_COLUMNS
            and (a not in SEND_COLUMNS or SEND_COLUMNS[a]["screens"])]


def _may_send_from(user, tab_code, channel):
    """A register's Send tick: its own answer, else its Transaction Send."""
    column = SEND_COLUMNS[channel]
    if tab_code not in column["screens"]:
        return False
    rows = _tab_permission_qs(user)
    if rows.filter(**{"tab_code": tab_code, f"can_{channel}": True}).exists():
        return True
    # Role by role: one that unticked this register does not lend its
    # Transaction Send right to it, while another role's still counts.
    owner = "user_id" if uses_individual_permissions(user) else "group_id"
    refused = rows.filter(**{"tab_code": tab_code, f"can_{channel}": False})
    return (rows.filter(tab_code=column["sender_tab"], can_add=True)
            .exclude(**{f"{owner}__in": refused.values(owner)}).exists())


def may_send_document(user, module, channel="whatsapp"):
    """Whether *user* may send this kind of document on this channel: Add on
    Transaction Send sends any, a register's own tick sends its own."""
    column = SEND_COLUMNS[channel]
    if user_can(user, column["sender_tab"], "add"):
        return True
    return any(user_can(user, tab, channel)
               for tab, name in column["screens"].items() if name == module)


def uses_individual_permissions(user):
    """True when this user's own matrix answers instead of their groups'.

    A switch on the profile rather than "are there rows": a matrix deliberately
    saved with nothing ticked has no rows either, and falling back to the groups
    there would hand someone every tab their role has at the moment their access
    was meant to be taken away.
    """
    from .models import UserProfile

    if not user or not getattr(user, "is_authenticated", False):
        return False
    return UserProfile.objects.filter(
        user=user, individual_permissions=True).exists()


def _tab_permission_qs(user, **filters):
    """The permission rows that answer for this user — theirs, or their groups'.

    Individual replaces group rather than adding to it, so this returns one or
    the other and never a union: an administrator who ticks four tabs on a
    person means those four, whatever their groups say.
    """
    from .models import GroupTabPermission, UserTabPermission

    if uses_individual_permissions(user):
        return UserTabPermission.objects.filter(user=user, **filters)
    return GroupTabPermission.objects.filter(group__in=user.groups.all(), **filters)


#: Screens a module rules person by person, as ``(tab codes, rights_for)``. A module registers itself; with
#: nothing registered, nothing here changes.
_MODULE_SCREEN_RIGHTS = []


def register_module_screen_rights(tab_codes, rights_for):
    """*rights_for(user)* returns ``None`` when the person has no settings of their own for these screens, else
    ``{tab code: the actions they hold}``. Their settings replace the groups' for these screens only."""
    entry = (frozenset(tab_codes), rights_for)
    if entry not in _MODULE_SCREEN_RIGHTS:
        _MODULE_SCREEN_RIGHTS.append(entry)


def module_screen_rights(user, tab_code=None):
    """``(screens ruled by the person's own module settings, {screen: actions held})``. Empty for someone on
    personal permissions for the whole ERP: that one list answers for every screen."""
    wanted = [(tabs, rights_for) for tabs, rights_for in _MODULE_SCREEN_RIGHTS
              if tab_code is None or tab_code in tabs]
    ruled, held = set(), {}
    if not wanted or uses_individual_permissions(user):
        return ruled, held
    for tabs, rights_for in wanted:
        own = rights_for(user)
        if own is not None:
            ruled |= tabs
            held.update(own)
    return ruled, held


def user_can(user, tab_code, action="view"):
    """Return True if *user* may perform *action* on the tab *tab_code*.

    On the website that is the Web Access matrix.  For a request from the phone app it is the group's
    Mobile Access instead, on its own, wherever the phone has a screen for the tab and the group has
    been set up; see ``user.services.phone_mode`` and ``mobile_access.phone_verdict``.
    """
    if _user_is_unrestricted(user):
        return True
    if not user or not user.is_authenticated:
        return False
    from .services.phone_mode import in_phone_mode

    if in_phone_mode():
        from .services.mobile_access import phone_verdict

        verdict = phone_verdict(user, tab_code, action)
        if verdict is not None:
            return verdict
    return web_user_can(user, tab_code, action)


def web_user_can(user, tab_code, action="view"):
    """The Web Access matrix's answer, whoever is asking.

    ``view`` means "can reach the page" and is granted when the group has *any*
    permission on the tab — giving, say, only Add implies access to the page so
    the user can actually use that Add. Other actions check their own flag.
    """
    if _user_is_unrestricted(user):
        return True
    if not user or not user.is_authenticated:
        return False
    ruled, held = module_screen_rights(user, tab_code)
    if tab_code in ruled:
        rights = held.get(tab_code, ())
        return action in rights if action in ACTIONS and action != "view" else bool(rights)
    if not user_has_any_matrix_config(user):
        return True
    if action not in ACTIONS:
        action = "view"
    if action in SEND_COLUMNS:
        return _may_send_from(user, tab_code, action)
    qs = _tab_permission_qs(user, tab_code=tab_code)
    if action == "view":
        return qs.filter(_any_action_q()).exists()
    return qs.filter(action_q(action)).exists()


def tab_action_perms(user, tab_code):
    """Dict of ``{action: bool}`` for *tab_code* — used to hide/show page buttons."""
    return {a: user_can(user, tab_code, a) for a in ACTIONS}


# ---------------------------------------------------------------------------
# What a write is, and what it needs
# ---------------------------------------------------------------------------

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

#: Sent as a POST, but only works something out or reads a file back.
READ_BY_POST = frozenset({
    "farm_route_calculate", "items_import_data", "item_price_list_revise_data",
    "item_price_list_upload_data", "transfer_charge_allocate_preview",
    "layer_narration_preview",
    "farm_distance_search", "farm_distance_reverse", "farm_distance_calculate",
    "farm_distance_compare", "farm_distance_matrix",
})

#: Writes that ask for no more than the right to open the screen: either that is
#: what the screen is for, or the view holds them to a rule of its own.
SELF_RULED_WRITES = frozenset({
    # Field work: recording where you are is using the page.
    "route_check_in", "route_check_out", "route_start_trip",
    "self_attendance_check_in", "self_attendance_check_out", "self_attendance_location_blocked",
    # Asking for a change is what someone without Edit does.
    "change_request_api_list",
})


def _is_self_ruled(url_name):
    if url_name in SELF_RULED_WRITES or url_name in REQUEST_CHANGE_URLS:
        return True
    # Layer documents have their own workflow rights (submit, approve, post)
    # and check the attachment rights themselves.
    return (url_name.startswith("layer_")
            and url_name.endswith(("_action", "_attachments")))


#: Forms whose name does not say what a POST to them does.
_PAGE_OPERATIONS = {
    "assign_groups": "change", "employee_access": "change",
    "daily_entry_geofence": "change",
    "role_data_scope": "change",
    "dashboard_access_form": "change", "mobile_access_form": "change",
    "env_default_thresholds": "change", "env_tapo_account": "change",
    "sms_settings_test": "change", "whatsapp_settings_test": "change",
    "payroll": "change", "payroll_run_all": "change",
    "employee_leave_details": "change", "save_attendance": "change",
    # One settings record, or a set that is replaced as a whole.
    "sms_settings": "change", "whatsapp_settings": "change",
    "api_tracking_app_tracking": "change",
    "breed_standard_save": "change", "organization_centre_mapping_save": "change",
    # Cancelling one of these removes it, and the view asks for Delete.
    "api_voucher_cancel": "delete", "api_petty_expense_cancel": "delete",
}

#: Addresses that change data and that no screen claims, so the matrix let any
#: signed-in user through: ``url name -> (screen, operation)``.  Only *changing*
#: is held to the screen's right.  Reading stays as it was, because several of
#: these also answer the dropdowns of other screens.  ``operation`` is None to
#: let the url name and method say what is being done.
#:
#: An address that changes data and is not here, or mapped to a screen some other
#: way, is open to any login.  user/tests/test_unmapped_writes.py lists what is
#: still open on purpose.
UNMAPPED_WRITES = {
    # The list address of a master also takes the save of a new row.
    "category_list": ("item_category", None),
    "item_list": ("items", None),
    "uom_list": ("unit_of_measurement", None),
    "vendor_group_list": ("vendor_groups", None),
    "financial_year_list": ("fin_year", None),
    "sales_price_list": ("sales_price_master", None),
    "chart-of-accounts_update": ("coa", None),
    "chart-of-accounts_delete": ("coa", None),
    "broiler_batches_create": ("broiler_batch", None),
    "feed_phase_master_duplicate": ("feed_phase_master_list", None),
    "gc_settlement_recalculate": ("gc_settlement", None),
    # Typing in the other costs and revenues on the P&L page changes figures.
    "production_pl_entry_save": ("production_pl_report", "change"),
    "route_save_as_template": ("farm_map_planner", None),
    "attendance": ("employee_attendance", None),
    # Sending the file needs Upload as well, which is asked first.
    "company_profile_logo": ("company_profile", "change"),
    # A set of mappings that is replaced as a whole.
    "warehouse_mapping_save_branch": ("warehouse_mapping", "change"),
    "warehouse_mapping_save_hatchery": ("warehouse_mapping", "change"),
    "warehouse_mapping_save_office_hatchery": ("warehouse_mapping", "change"),
    "farm_location_capture_clear": ("farm_location_capture_list", "change"),
    "env_alert_acknowledge": ("env_alert_list", "change"),
    "env_alert_clear_all": ("env_alert_list", "delete"),
    "env_hub_regenerate_token": ("env_hub_list", "change"),
}

#: Words in a url name that say what posting to it does.
_WRITE_WORDS = {
    "delete": "delete", "remove": "delete",
    "add": "create", "create": "create", "new": "create",
    "duplicate": "create", "import": "create", "upload": "create",
    "send": "create",
    "edit": "change", "update": "change", "approve": "change",
    "reject": "change", "toggle": "change", "lock": "change",
    "cancel": "change", "post": "change", "bulk": "change",
    "recalculate": "change", "relieve": "change", "complete": "change",
    "dismiss": "change", "undo": "change", "retry": "change",
    "refresh": "change", "revise": "change",
}


def write_operation(url_name, method, has_record_id=False):
    """``"create"``, ``"change"`` or ``"delete"``, or None when nothing more
    than opening the screen is asked for.

    The method answers when it can. A POST is read from the url name, last word
    first (``item_price_list_bulk_create`` creates), and failing that from
    whether it names a record: without one it is a new entry.
    """
    if method not in UNSAFE_METHODS:
        return None
    url_name = url_name or ""
    if url_name in READ_BY_POST or _is_self_ruled(url_name):
        return None
    if method == "DELETE":
        return "delete"
    if method in ("PUT", "PATCH"):
        return "change"
    if url_name in _PAGE_OPERATIONS:
        return _PAGE_OPERATIONS[url_name]
    for word in reversed(url_name.split("_")):
        if word in _WRITE_WORDS:
            return _WRITE_WORDS[word]
    return "change" if has_record_id else "create"


def missing_write_right(user, tab_code, operation):
    """The first right *operation* needs and *user* lacks on the tab, or None."""
    for action in WRITE_RIGHTS[operation]:
        if not user_can(user, tab_code, action):
            return action
    return None


def upload_tabs_for(url_name, tab=None):
    """The screens whose Upload tick covers a file sent to this address, or ().

    *tab* is what the middleware resolved the address to, if anything. Field
    work and change requests keep their own rule.
    """
    if url_name in SELF_RULED_WRITES:
        return ()
    if url_name in _ATTACHMENT_URLS:
        return _ATTACHMENT_URLS[url_name]
    if url_name in SHARED_TAB_URLS:
        return SHARED_TAB_URLS[url_name]
    return (tab,) if tab in UPLOAD_TABS else ()


#: Stock Transfer addresses the Chicks Placement screen also lives on: a
#: placement is saved as a stock transfer. Holding the right on that second
#: screen opens the address, **for placements only** -- the view is told
#: through ``request.limited_to`` and must hold itself to that. Do not add an
#: address here without doing so.
LIMITED_ACCESS = {
    url_name: "chicks_placement_list"
    for url_name in (
        "stock_transfer_api_list", "stock_transfer_api",
        "stock_transfer_farm_batches", "stock_transfer_item_lookup",
        "stock_transfer_stock_lookup",
    )
}


#: Addresses that hand over a printable page or a file. They need Print, as
#: ``?export=`` on a report already does.
PRINT_URLS = {
    "gc_settlement_print": "gc_settlement",
    "ready_bird_lifting_print": "ready_bird_lifting_list",
    "organization_centre_export_excel": "organization_centre",
    "api_coa_export": "coa",
    "farm_distance_export": "farm_distance_finder",
}

#: Pages of their own, outside the site's layout, that carry a Print button.
#: They can be read without Print; they cannot be printed.
PRINT_PAGE_TABS = {
    "voucher_transaction_history": "vouchers",
    "petty_expense_transaction_history": "petty_expense_list",
    "stock_transfer_transaction_history": "stock_transfer_list",
}


#: Sections shown under another name than the one permissions are kept by.
SECTION_TITLES = {("broiler", "Utilities"): "Tools & Utilities"}


def section_title(nav, label):
    return SECTION_TITLES.get((nav, label), label)


#: tab code -> (nav label, section label, tab label), for the breadcrumb.
TAB_TRAIL = {}
for _module in MODULE_REGISTRY:
    for _section in _module["sections"]:
        for _tab in _section["tabs"]:
            _title = section_title(_module["nav"], _section["label"])
            TAB_TRAIL.setdefault(_tab[0], (_module["label"], _title, _tab[1]))
            for _extra in (_tab[2] if len(_tab) > 2 else ()):
                TAB_TRAIL.setdefault(_extra, (_module["label"], _title, _tab[1]))
# A page that answers to another tab's tick but is a page of its own, named as itself.
TAB_TRAIL["my_route_today"] = TAB_TRAIL["route_history"][:2] + ("My Route Today",)


def breadcrumb_for(url_name, viewable=None):
    """``[{"label", "url"}, …]`` for a page, derived from the nav registry.

    The registry already knows which module and section every tab belongs to,
    so the trail is computed rather than written into each of the ~180
    templates — and it cannot drift from the nav, because it is the nav.

    The module and section steps are unlinked: a module is a dropdown rather
    than a page, and the section's landing page depends on what the user may
    view, which the caller passes in.
    """
    from django.urls import NoReverseMatch, reverse

    if not url_name:
        return []
    trail = TAB_TRAIL.get(url_name)
    if trail is None:
        resolved = resolve_action(url_name) or derive_tab(url_name)
        if resolved:
            trail = TAB_TRAIL.get(resolved[0])
    if trail is None:
        return []

    nav_label, section_label, tab_label = trail
    crumbs = [{"label": nav_label, "url": ""}, {"label": section_label, "url": ""}]
    url = ""
    if viewable is None or url_name in viewable:
        try:
            url = reverse(url_name)
        except NoReverseMatch:
            url = ""
    crumbs.append({"label": tab_label, "url": url, "current": True})
    return crumbs


def user_sees_dashboard(user):
    """Whether the dashboard is available to this user.

    ``GroupAccessProfile.dashboard`` was stored and never read, so a group with
    it switched off still landed on the full dashboard. Combined the same way as
    every other permission here: granted in any group is granted, and a user
    with no profile at all is unrestricted.
    """
    from .models import GroupAccessProfile

    if _user_is_unrestricted(user):
        return True
    if not user or not user.is_authenticated:
        return False
    profiles = GroupAccessProfile.objects.filter(group__in=user.groups.all())
    if not profiles.exists():
        return True
    return profiles.filter(dashboard=True).exists()


def first_landing_url(user):
    """Where to send someone who has no dashboard — the first page they can
    open. ``None`` when there is nowhere to send them."""
    from django.urls import NoReverseMatch, reverse

    viewable = allowed_view_tabs(user)
    for _nav, _section, code, _label, _extra in iter_tabs():
        if code in viewable:
            try:
                return reverse(code)
            except NoReverseMatch:
                continue
    return None


def allowed_view_tabs(user):
    """Set of tab codes the user may *view* — used for nav-hiding."""
    tabs = _allowed_view_tabs_by_matrix(user)
    if user and user.is_authenticated and not _user_is_unrestricted(user):
        ruled, held = module_screen_rights(user)
        if ruled:
            tabs = (tabs - ruled) | {code for code, rights in held.items() if rights}
        from .services.phone_mode import in_phone_mode

        if in_phone_mode():
            from .services.mobile_access import phone_view_tabs

            tabs = phone_view_tabs(user, tabs)
    return tabs


def _allowed_view_tabs_by_matrix(user):
    """What the ERP-wide matrix lets the user view."""
    if _user_is_unrestricted(user) or (
        user and user.is_authenticated and not user_has_any_matrix_config(user)
    ):
        return set(ALL_TAB_CODES)
    if not user or not user.is_authenticated:
        return set()
    # Any ticked action grants page access (see user_can).
    return set(
        _tab_permission_qs(user).filter(_any_action_q())
        .values_list("tab_code", flat=True)
    )


# ---------------------------------------------------------------------------
# Hiding a module, a section or a tab from the menu
# ---------------------------------------------------------------------------

def menu_key(kind, ident):
    """The stored name of a menu entry: ``nav:broiler`` (a module in the top
    bar), ``sec:broiler_master`` (a section of it) or ``tab:broiler_farm_list``."""
    return f"{kind}:{ident}"


def _menu_key_tabs():
    keys = {}
    for nav, codes in NAV_GROUPS.items():
        keys[menu_key("nav", nav)] = codes
    for sec, codes in SECTION_GROUPS.items():
        keys[menu_key("sec", sec)] = codes
    for code in ALL_TAB_CODES:
        keys[menu_key("tab", code)] = {code}
    return keys


MENU_KEY_TABS = _menu_key_tabs()


def clean_menu_keys(keys):
    """Only keys that name something in the menu, in a stable order."""
    return sorted({k for k in (keys or ()) if k in MENU_KEY_TABS})


def menu_tabs_for_keys(keys):
    """Every tab code the given menu keys cover."""
    tabs = set()
    for key in keys or ():
        tabs |= MENU_KEY_TABS.get(key, set())
    return tabs


def menu_hidden_tabs(user, viewable):
    """The viewable tabs this person's menu leaves out.

    Hiding is for the menu only; ``allowed_view_tabs`` and every right stay as
    they were. Someone who is unrestricted (a superuser, an Admin role) always
    sees everything listed, so an administrator can still find what they hid.
    A person with their own matrix uses their own list; anyone else, their
    roles'. A tab with several roles behind it is left out only when every role
    that grants it hides it, so one role cannot hide what another gives.
    """
    if not user or not getattr(user, "is_authenticated", False) or not viewable:
        return set()
    if _user_is_unrestricted(user):
        return set()
    from .models import GroupAccessProfile, GroupTabPermission, UserProfile

    if uses_individual_permissions(user):
        listed = (UserProfile.objects.filter(user=user)
                  .values_list("menu_hidden", flat=True).first())
        return menu_tabs_for_keys(listed) & set(viewable)

    group_ids = list(user.groups.values_list("id", flat=True))
    hides = {gid: menu_tabs_for_keys(keys)
             for gid, keys in GroupAccessProfile.objects
             .filter(group_id__in=group_ids).values_list("group_id", "menu_hidden")
             if keys}
    if not hides:
        return set()
    granted = {}
    for gid, code in (GroupTabPermission.objects.filter(group_id__in=group_ids)
                      .filter(_any_action_q()).values_list("group_id", "tab_code")):
        granted.setdefault(code, set()).add(gid)
    return {code for code in viewable
            if granted.get(code)
            and all(code in hides.get(gid, ()) for gid in granted[code])}


def menu_view_tabs(user, viewable=None):
    """The tabs the menu lists: those viewable, less those hidden from it."""
    viewable = allowed_view_tabs(user) if viewable is None else viewable
    listed = set(viewable) - menu_hidden_tabs(user, viewable)
    # The Security & Access pages answer to their own permissions, not to the screen matrix, so the
    # menu lists them for those who hold one.
    from security import access as security_access

    return (listed - set(security_access.TAB_PERMISSIONS)) | security_access.open_tabs(user)


def allowed_nav_groups(user, viewable=None):
    """Set of top-level navbar keys that have at least one viewable tab."""
    viewable = allowed_view_tabs(user) if viewable is None else viewable
    return {nav for nav, codes in NAV_GROUPS.items() if codes & viewable}


def allowed_section_groups(user, viewable=None):
    """Set of section-keys that have at least one viewable tab — used to
    hide individual section links (Master/Transactions/Reports/…) inside a
    navbar dropdown the user only partially has access to."""
    viewable = allowed_view_tabs(user) if viewable is None else viewable
    return {key for key, codes in SECTION_GROUPS.items() if codes & viewable}


def section_landing_urls(user, viewable=None):
    """Map section-key -> URL of the first tab in that section the user can
    view, so section navbar links never land on a page the user can't open."""
    from django.urls import reverse, NoReverseMatch

    viewable = allowed_view_tabs(user) if viewable is None else viewable
    urls = {}
    for key, codes in SECTION_TABS.items():
        for code in codes:
            if code in viewable:
                try:
                    urls[key] = reverse(code)
                except NoReverseMatch:
                    continue
                break
    return urls
