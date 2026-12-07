"""How the Layer module plugs into the existing Web-Access matrix.

``user/access.py`` imports these three values and nothing else from here, so
everything Layer-specific about permissions is read in one place. Each tab code
is also its Django url-name, which is how the matrix, the nav and the
view-guard middleware all find it.

A page that mutates data is named ``<base>_<verb>`` (``layer_farm_add``) so the
middleware resolves it to an add/edit/delete right on the owning tab through
``ACTION_BASES``. Endpoints that do not fit that shape (workflow transitions,
activation) are listed in ``URL_OVERRIDES`` with the right they need.
"""

MODULE = {
    "nav": "layer",
    "label": "Layer",
    "sections": [
        {
            "label": "Dashboard",
            "tabs": [
                ("layer_dashboard", "Layer Dashboard"),
            ],
        },
        {
            "label": "Master",
            "tabs": [
                ("layer_branch_list", "Layer Unit"),
                ("layer_farm_list", "Layer Farm"),
                ("layer_shed_list", "Layer Shed"),
                ("layer_breed_list", "Layer Breed"),
                ("layer_standard_list", "Production Standard"),
                ("layer_vaccination_schedule_list", "Vaccination Schedule"),
                ("layer_shed_sensor_list", "Shed Sensors"),
                ("layer_collection_round_list", "Collection Round"),
                ("layer_egg_grade_list", "Egg Grade"),
                ("layer_pack_unit_list", "Pack Unit"),
                ("layer_egg_rate_list", "Egg Rate"),
                ("layer_expense_category_list", "Expense Category"),
                ("layer_flock_budget_list", "Flock Budget"),
                ("layer_feed_schedule_list", "Feed Schedule"),
                ("layer_equipment_list", "Equipment"),
            ],
        },
        {
            "label": "Egg Production",
            "tabs": [
                ("layer_egg_collection_list", "Egg Collection"),
                ("layer_egg_grading_list", "Egg Grading"),
                ("layer_egg_inspection_list", "Egg Inspection"),
                ("layer_egg_packing_list", "Egg Packing"),
                ("layer_egg_transfer_list", "Egg Transfer"),
                ("layer_stock_verification_list", "Stock Verification"),
            ],
        },
        {
            "label": "Flock & Rearing",
            "tabs": [
                ("layer_flock_list", "Flock Master"),
                ("layer_chick_receipt_list", "Chick Receipt"),
                ("layer_placement_list", "Placement"),
                ("layer_bird_transfer_list", "Bird Transfer"),
                ("layer_flock_closure_list", "Flock Closure"),
                ("layer_flock_expense_list", "Flock Expense"),
                ("layer_daily_record_list", "Daily Record"),
                ("layer_feed_consumption_list", "Feed Consumption"),
                ("layer_weight_record_list", "Weight Monitoring"),
                ("layer_health_event_list", "Vaccination & Medicine"),
            ],
        },
        {
            "label": "Sales",
            "tabs": [
                ("layer_egg_sale_list", "Egg Sale"),
                ("layer_egg_sale_return_list", "Egg Sale Return"),
                ("layer_customer_receipt_list", "Customer Receipt"),
                ("layer_bird_sale_list", "Spent Hen Sale"),
                ("layer_sales_order_list", "Sales Order"),
                ("layer_egg_dispatch_list", "Egg Dispatch"),
            ],
        },
        {
            "label": "Reports",
            "tabs": [
                ("layer_flock_register_report", "Flock Register"),
                ("layer_placement_report", "Placement Report"),
                ("layer_population_report", "Bird Population"),
                ("layer_mortality_report", "Mortality & Culling"),
                ("layer_feed_report", "Feed Consumption Report"),
                ("layer_weight_report", "Weight vs Standard"),
                ("layer_vaccination_due_report", "Vaccinations Due"),
                ("layer_egg_production_report", "Egg Production (Hen-Day)"),
                ("layer_egg_grading_report", "Egg Grading Report"),
                ("layer_egg_stock_report", "Egg Stock"),
                ("layer_egg_wastage_report", "Egg Breakage & Wastage"),
                ("layer_reconciliation_report", "Daily Flock Reconciliation"),
                ("layer_sales_report", "Layer Sales Register"),
                ("layer_customer_outstanding_report", "Layer Customer Outstanding"),
                ("layer_flock_cost_ledger_report", "Flock Cost Ledger"),
                ("layer_flock_profit_report", "Flock Cost & Profitability"),
                ("layer_weekly_cost_report", "Weekly Cost per Egg"),
                ("layer_budget_report", "Budget vs Actual"),
                ("layer_feed_plan_report", "Feed Plan vs Actual"),
            ],
        },
        {
            "label": "Settings",
            "tabs": [
                ("layer_workflow_settings", "Access & Workflow Settings"),
            ],
        },
    ],
}

# "<base>" of a "<base>_add / _edit / _delete" url-name -> owning tab code.
ACTION_BASES = {
    "layer_equipment": "layer_equipment_list",
    "layer_feed_schedule": "layer_feed_schedule_list",
    "layer_flock_budget": "layer_flock_budget_list",
    "layer_sales_order": "layer_sales_order_list",
    "layer_egg_dispatch": "layer_egg_dispatch_list",
    "layer_stock_verification": "layer_stock_verification_list",
    "layer_egg_transfer": "layer_egg_transfer_list",
    "layer_bird_transfer": "layer_bird_transfer_list",
    "layer_branch": "layer_branch_list",
    "layer_farm": "layer_farm_list",
    "layer_shed": "layer_shed_list",
    "layer_breed": "layer_breed_list",
    "layer_standard": "layer_standard_list",
    "layer_flock": "layer_flock_list",
    "layer_chick_receipt": "layer_chick_receipt_list",
    "layer_placement": "layer_placement_list",
    "layer_vaccination_schedule": "layer_vaccination_schedule_list",
    "layer_shed_sensor": "layer_shed_sensor_list",
    "layer_daily_record": "layer_daily_record_list",
    "layer_feed_consumption": "layer_feed_consumption_list",
    "layer_weight_record": "layer_weight_record_list",
    "layer_health_event": "layer_health_event_list",
    "layer_collection_round": "layer_collection_round_list",
    "layer_egg_grade": "layer_egg_grade_list",
    "layer_pack_unit": "layer_pack_unit_list",
    "layer_egg_collection": "layer_egg_collection_list",
    "layer_egg_grading": "layer_egg_grading_list",
    "layer_egg_inspection": "layer_egg_inspection_list",
    "layer_egg_packing": "layer_egg_packing_list",
    "layer_egg_rate": "layer_egg_rate_list",
    "layer_egg_sale": "layer_egg_sale_list",
    "layer_egg_sale_return": "layer_egg_sale_return_list",
    "layer_customer_receipt": "layer_customer_receipt_list",
    "layer_bird_sale": "layer_bird_sale_list",
    "layer_flock_closure": "layer_flock_closure_list",
    "layer_expense_category": "layer_expense_category_list",
    "layer_flock_expense": "layer_flock_expense_list",
}

# url-name -> (tab code, action). Workflow transitions are gated on being able
# to see the register here; the specific approval right is then checked against
# LayerWorkflowPermission inside the view.
URL_OVERRIDES = {
    "layer_narration_preview": ("layer_dashboard", "view"),
    # Duplicate-entry alert: spans every document type, so the view itself checks that document's add/edit right.
    "layer_duplicate_check": ("layer_dashboard", "view"),
    "layer_egg_sale_challan": ("layer_egg_sale_list", "view"),
    "layer_egg_dispatch_challan": ("layer_egg_dispatch_list", "view"),
    "layer_egg_dispatch_action": ("layer_egg_dispatch_list", "view"),
    "layer_sales_order_action": ("layer_sales_order_list", "view"),
    "layer_stock_verification_action": ("layer_stock_verification_list", "view"),
    "layer_egg_transfer_action": ("layer_egg_transfer_list", "view"),
    "layer_bird_transfer_action": ("layer_bird_transfer_list", "view"),
    "layer_standard_lines": ("layer_standard_list", "edit"),
    "layer_standard_activate": ("layer_standard_list", "edit"),
    "layer_standard_new_version": ("layer_standard_list", "add"),
    "layer_chick_receipt_action": ("layer_chick_receipt_list", "view"),
    "layer_placement_action": ("layer_placement_list", "view"),
    "layer_workflow_settings_save": ("layer_workflow_settings", "edit"),
    "layer_summary_send": ("layer_workflow_settings", "edit"),
    "layer_user_access_update": ("layer_workflow_settings", "edit"),
    "layer_permission_template_save": ("layer_workflow_settings", "edit"),
    "layer_permission_template_delete": ("layer_workflow_settings", "edit"),
    "layer_farm_photo_add": ("layer_farm_list", "edit"),
    "layer_farm_photo_delete": ("layer_farm_list", "edit"),
    "layer_farm_document_add": ("layer_farm_list", "edit"),
    "layer_farm_document_delete": ("layer_farm_list", "edit"),
    "layer_farm_document_download": ("layer_farm_list", "view"),
    "layer_daily_record_action": ("layer_daily_record_list", "view"),
    "layer_feed_consumption_action": ("layer_feed_consumption_list", "view"),
    "layer_weight_record_action": ("layer_weight_record_list", "view"),
    "layer_health_event_action": ("layer_health_event_list", "view"),
    "layer_egg_collection_action": ("layer_egg_collection_list", "view"),
    "layer_egg_grading_action": ("layer_egg_grading_list", "view"),
    "layer_egg_inspection_action": ("layer_egg_inspection_list", "view"),
    "layer_egg_packing_action": ("layer_egg_packing_list", "view"),
    "layer_egg_sale_action": ("layer_egg_sale_list", "view"),
    "layer_egg_sale_return_action": ("layer_egg_sale_return_list", "view"),
    "layer_customer_receipt_action": ("layer_customer_receipt_list", "view"),
    "layer_bird_sale_action": ("layer_bird_sale_list", "view"),
    "layer_flock_closure_action": ("layer_flock_closure_list", "view"),
    "layer_flock_expense_action": ("layer_flock_expense_list", "view"),
    "layer_shed_climate": ("layer_daily_record_list", "view"),
    "layer_shed_options": ("layer_placement_list", "view"),
    "layer_receipt_options": ("layer_placement_list", "view"),
}

#: Saves the ERP must judge as changes, whatever their last word says: every address above that Edit governs.
PAGE_OPERATIONS = {name: "change" for name, (_tab, action) in URL_OVERRIDES.items() if action == "edit"}


#: Documents that take attachments (every Layer document). The address is guarded by the document's own tab:
#: reaching it takes the tab's view right; the view itself then asks Add to upload and Edit to remove.
ATTACHMENT_DOCS = (
    "daily_record", "feed_consumption", "weight_record", "health_event", "egg_collection", "egg_grading",
    "egg_inspection", "egg_packing", "egg_transfer", "stock_verification", "chick_receipt", "placement",
    "bird_transfer", "flock_closure", "flock_expense", "egg_sale", "egg_sale_return", "customer_receipt",
    "bird_sale", "sales_order", "egg_dispatch",
)
URL_OVERRIDES.update({f"layer_{key}_attachments": (f"layer_{key}_list", "view") for key in ATTACHMENT_DOCS})
URL_OVERRIDES["layer_farm_attachments"] = ("layer_farm_list", "view")


# Documents the phone offers to stamp with its position: those made where the birds, eggs or stock are.
# Office entries (expenses, receipts, orders, returns) are left out.
LOCATION_DOCS = (
    "chick_receipt", "placement", "daily_record", "feed_consumption", "weight_record", "health_event",
    "egg_collection", "egg_grading", "egg_inspection", "egg_packing", "egg_transfer", "stock_verification",
    "bird_transfer", "flock_closure", "egg_sale", "bird_sale", "egg_dispatch",
)

# Tabs where several records can be entered in one go (see layer/multi.py). ``common`` fields are entered
# once for the batch; every other field is a column of the table. Documents that already hold lines (egg
# grading, sales, orders, transfers of eggs, stock counts) and one-off events (chick receipt, spent-hen
# sale, flock closure) are deliberately not here.
MULTI = {
    "daily_record": {"kind": "doc", "common": ["date", "supervisor"]},
    "feed_consumption": {"kind": "doc", "common": ["date"]},
    "egg_collection": {"kind": "doc", "common": ["date", "round", "supervisor"]},
    "weight_record": {"kind": "doc", "common": ["date"]},
    "health_event": {"kind": "doc", "common": ["date"]},
    "egg_inspection": {"kind": "doc", "common": ["date"]},
    "egg_packing": {"kind": "doc", "common": ["date", "farm"]},
    "placement": {"kind": "doc", "common": ["date"]},
    "bird_transfer": {"kind": "doc", "common": ["date"]},
    "flock_expense": {"kind": "doc", "common": ["date"]},
    "customer_receipt": {"kind": "doc", "common": ["date", "farm"]},
    "shed": {"kind": "master", "common": ["farm"],
             "skip": ["feeder_type", "feeder_count", "drinker_type", "drinker_count", "egg_collection_system",
                      "remarks"]},
    "egg_rate": {"kind": "master", "common": ["effective_from", "customer"]},
    "vaccination_schedule": {"kind": "master", "common": ["breed"]},
    "feed_schedule": {"kind": "master", "common": ["breed"]},
    "equipment": {"kind": "master", "common": ["farm"]},
    "egg_grade": {"kind": "master", "common": []},
    "pack_unit": {"kind": "master", "common": []},
    "collection_round": {"kind": "master", "common": []},
    "expense_category": {"kind": "master", "common": []},
    "shed_sensor": {"kind": "master", "common": []},
    "flock_budget": {"kind": "master", "common": []},
}

# Opening the table and saving from it is adding.
URL_OVERRIDES.update({f"layer_{key}_multi": (f"layer_{key}_list", "add") for key in MULTI})
