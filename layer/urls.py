"""Layer module URLs, all under /layer/.

Names follow the contract in ``layer.registry``: a tab's primary page is named
exactly as its tab code, and mutating pages are ``<base>_add / _edit / _delete``.
"""
from django.urls import path

from layer import attachments, duplicates
from layer.multi import multi_view
from layer.registry import ATTACHMENT_DOCS, MULTI

from layer import views as v
from layer.views_user_access import user_access_update

urlpatterns = [
    path("layer/", v.dashboard, name="layer_dashboard"),

    # masters
    path("layer/branches/", v.branch_list, name="layer_branch_list"),
    path("layer/branches/add/", v.branch_form, name="layer_branch_add"),
    path("layer/branches/<int:pk>/edit/", v.branch_form, name="layer_branch_edit"),
    path("layer/branches/<int:pk>/toggle-active/", v.branch_toggle, name="layer_branch_toggle_active"),
    path("layer/branches/<int:pk>/delete/", v.branch_delete, name="layer_branch_delete"),

    path("layer/farms/", v.farm_list, name="layer_farm_list"),
    # Duplicate-entry alert the Layer Add pages ask as a form is filled in.
    path("layer/duplicate-check/<str:key>/", duplicates.duplicate_check, name="layer_duplicate_check"),
    path("layer/farms/add/", v.farm_form, name="layer_farm_add"),
    path("layer/farms/<int:pk>/", v.farm_detail, name="layer_farm_detail"),
    path("layer/farms/<int:pk>/edit/", v.farm_form, name="layer_farm_edit"),
    path("layer/farms/<int:pk>/photos/add/", v.farm_photo_add, name="layer_farm_photo_add"),
    path("layer/farms/<int:pk>/photos/<int:photo_pk>/delete/", v.farm_photo_delete, name="layer_farm_photo_delete"),
    path("layer/farms/<int:pk>/documents/add/", v.farm_document_add, name="layer_farm_document_add"),
    path("layer/farms/<int:pk>/documents/<int:doc_pk>/delete/", v.farm_document_delete, name="layer_farm_document_delete"),
    path("layer/farms/<int:pk>/documents/<int:doc_pk>/download/", v.farm_document_download, name="layer_farm_document_download"),
    path("layer/farms/<int:pk>/toggle-active/", v.farm_toggle, name="layer_farm_toggle_active"),
    path("layer/farms/<int:pk>/delete/", v.farm_delete, name="layer_farm_delete"),

    path("layer/sheds/", v.shed_list, name="layer_shed_list"),
    path("layer/sheds/add/", v.shed_form, name="layer_shed_add"),
    path("layer/sheds/<int:pk>/", v.shed_detail, name="layer_shed_detail"),
    path("layer/sheds/<int:pk>/edit/", v.shed_form, name="layer_shed_edit"),
    path("layer/sheds/<int:pk>/toggle-active/", v.shed_toggle, name="layer_shed_toggle_active"),
    path("layer/sheds/<int:pk>/delete/", v.shed_delete, name="layer_shed_delete"),

    path("layer/breeds/", v.breed_list, name="layer_breed_list"),
    path("layer/breeds/add/", v.breed_form, name="layer_breed_add"),
    path("layer/breeds/<int:pk>/edit/", v.breed_form, name="layer_breed_edit"),
    path("layer/breeds/<int:pk>/toggle-active/", v.breed_toggle, name="layer_breed_toggle_active"),
    path("layer/breeds/<int:pk>/delete/", v.breed_delete, name="layer_breed_delete"),

    path("layer/standards/", v.standard_list, name="layer_standard_list"),
    path("layer/standards/add/", v.standard_form, name="layer_standard_add"),
    path("layer/standards/<int:pk>/edit/", v.standard_form, name="layer_standard_edit"),
    path("layer/standards/<int:pk>/lines/", v.standard_lines, name="layer_standard_lines"),
    path("layer/standards/<int:pk>/activate/", v.standard_activate, name="layer_standard_activate"),
    path("layer/standards/<int:pk>/new-version/", v.standard_new_version,
         name="layer_standard_new_version"),
    path("layer/standards/<int:pk>/delete/", v.standard_delete, name="layer_standard_delete"),


    path("layer/vaccination-schedule/", v.vaccination_schedule_list, name="layer_vaccination_schedule_list"),
    path("layer/vaccination-schedule/add/", v.vaccination_schedule_form, name="layer_vaccination_schedule_add"),
    path("layer/vaccination-schedule/<int:pk>/edit/", v.vaccination_schedule_form, name="layer_vaccination_schedule_edit"),
    path("layer/vaccination-schedule/<int:pk>/toggle-active/", v.vaccination_schedule_toggle, name="layer_vaccination_schedule_toggle_active"),
    path("layer/vaccination-schedule/<int:pk>/delete/", v.vaccination_schedule_delete, name="layer_vaccination_schedule_delete"),

    path("layer/shed-sensors/", v.shed_sensor_list, name="layer_shed_sensor_list"),
    path("layer/shed-sensors/add/", v.shed_sensor_form, name="layer_shed_sensor_add"),
    path("layer/shed-sensors/<int:pk>/edit/", v.shed_sensor_form, name="layer_shed_sensor_edit"),
    path("layer/shed-sensors/<int:pk>/toggle-active/", v.shed_sensor_toggle, name="layer_shed_sensor_toggle_active"),
    path("layer/shed-sensors/<int:pk>/delete/", v.shed_sensor_delete, name="layer_shed_sensor_delete"),


    path("layer/collection-rounds/", v.collection_round_list, name="layer_collection_round_list"),
    path("layer/collection-rounds/add/", v.collection_round_form, name="layer_collection_round_add"),
    path("layer/collection-rounds/<int:pk>/edit/", v.collection_round_form, name="layer_collection_round_edit"),
    path("layer/collection-rounds/<int:pk>/toggle-active/", v.collection_round_toggle, name="layer_collection_round_toggle_active"),
    path("layer/collection-rounds/<int:pk>/delete/", v.collection_round_delete, name="layer_collection_round_delete"),

    path("layer/egg-grades/", v.egg_grade_list, name="layer_egg_grade_list"),
    path("layer/egg-grades/add/", v.egg_grade_form, name="layer_egg_grade_add"),
    path("layer/egg-grades/<int:pk>/edit/", v.egg_grade_form, name="layer_egg_grade_edit"),
    path("layer/egg-grades/<int:pk>/toggle-active/", v.egg_grade_toggle, name="layer_egg_grade_toggle_active"),
    path("layer/egg-grades/<int:pk>/delete/", v.egg_grade_delete, name="layer_egg_grade_delete"),

    path("layer/pack-units/", v.pack_unit_list, name="layer_pack_unit_list"),
    path("layer/pack-units/add/", v.pack_unit_form, name="layer_pack_unit_add"),
    path("layer/pack-units/<int:pk>/edit/", v.pack_unit_form, name="layer_pack_unit_edit"),
    path("layer/pack-units/<int:pk>/toggle-active/", v.pack_unit_toggle, name="layer_pack_unit_toggle_active"),
    path("layer/pack-units/<int:pk>/delete/", v.pack_unit_delete, name="layer_pack_unit_delete"),

    # flocks
    path("layer/flocks/", v.flock_list, name="layer_flock_list"),
    path("layer/flocks/add/", v.flock_form, name="layer_flock_add"),
    path("layer/flocks/<int:pk>/", v.flock_detail, name="layer_flock_detail"),
    path("layer/flocks/<int:pk>/edit/", v.flock_form, name="layer_flock_edit"),
    path("layer/flocks/<int:pk>/delete/", v.flock_delete, name="layer_flock_delete"),

    # chick receipts
    path("layer/chick-receipts/", v.receipt_list, name="layer_chick_receipt_list"),
    path("layer/chick-receipts/add/", v.receipt_form, name="layer_chick_receipt_add"),
    path("layer/chick-receipts/<int:pk>/", v.receipt_detail, name="layer_chick_receipt_detail"),
    path("layer/chick-receipts/<int:pk>/edit/", v.receipt_form, name="layer_chick_receipt_edit"),
    path("layer/chick-receipts/<int:pk>/action/", v.receipt_action, name="layer_chick_receipt_action"),
    path("layer/chick-receipts/<int:pk>/delete/", v.receipt_delete, name="layer_chick_receipt_delete"),

    # placements
    path("layer/placements/", v.placement_list, name="layer_placement_list"),
    path("layer/placements/add/", v.placement_form, name="layer_placement_add"),
    path("layer/placements/<int:pk>/", v.placement_detail, name="layer_placement_detail"),
    path("layer/placements/<int:pk>/edit/", v.placement_form, name="layer_placement_edit"),
    path("layer/placements/<int:pk>/action/", v.placement_action, name="layer_placement_action"),
    path("layer/placements/<int:pk>/delete/", v.placement_delete, name="layer_placement_delete"),
    path("layer/placements/shed-options/", v.shed_options, name="layer_shed_options"),
    path("layer/placements/receipt-options/", v.receipt_options, name="layer_receipt_options"),

    # rearing

    path("layer/daily-records/", v.daily_record_list, name="layer_daily_record_list"),
    path("layer/daily-records/add/", v.daily_record_form, name="layer_daily_record_add"),
    path("layer/daily-records/<int:pk>/", v.daily_record_detail, name="layer_daily_record_detail"),
    path("layer/daily-records/<int:pk>/edit/", v.daily_record_form, name="layer_daily_record_edit"),
    path("layer/daily-records/<int:pk>/action/", v.daily_record_action, name="layer_daily_record_action"),
    path("layer/daily-records/<int:pk>/delete/", v.daily_record_delete, name="layer_daily_record_delete"),

    path("layer/feed-consumption/", v.feed_consumption_list, name="layer_feed_consumption_list"),
    path("layer/feed-consumption/add/", v.feed_consumption_form, name="layer_feed_consumption_add"),
    path("layer/feed-consumption/<int:pk>/", v.feed_consumption_detail, name="layer_feed_consumption_detail"),
    path("layer/feed-consumption/<int:pk>/edit/", v.feed_consumption_form, name="layer_feed_consumption_edit"),
    path("layer/feed-consumption/<int:pk>/action/", v.feed_consumption_action, name="layer_feed_consumption_action"),
    path("layer/feed-consumption/<int:pk>/delete/", v.feed_consumption_delete, name="layer_feed_consumption_delete"),

    path("layer/weight-records/", v.weight_record_list, name="layer_weight_record_list"),
    path("layer/weight-records/add/", v.weight_record_form, name="layer_weight_record_add"),
    path("layer/weight-records/<int:pk>/", v.weight_record_detail, name="layer_weight_record_detail"),
    path("layer/weight-records/<int:pk>/edit/", v.weight_record_form, name="layer_weight_record_edit"),
    path("layer/weight-records/<int:pk>/action/", v.weight_record_action, name="layer_weight_record_action"),
    path("layer/weight-records/<int:pk>/delete/", v.weight_record_delete, name="layer_weight_record_delete"),

    path("layer/health-events/", v.health_event_list, name="layer_health_event_list"),
    path("layer/health-events/add/", v.health_event_form, name="layer_health_event_add"),
    path("layer/health-events/<int:pk>/", v.health_event_detail, name="layer_health_event_detail"),
    path("layer/health-events/<int:pk>/edit/", v.health_event_form, name="layer_health_event_edit"),
    path("layer/health-events/<int:pk>/action/", v.health_event_action, name="layer_health_event_action"),
    path("layer/health-events/<int:pk>/delete/", v.health_event_delete, name="layer_health_event_delete"),

    path("layer/egg-collections/", v.egg_collection_list, name="layer_egg_collection_list"),
    path("layer/egg-collections/add/", v.egg_collection_form, name="layer_egg_collection_add"),
    path("layer/egg-collections/<int:pk>/", v.egg_collection_detail, name="layer_egg_collection_detail"),
    path("layer/egg-collections/<int:pk>/edit/", v.egg_collection_form, name="layer_egg_collection_edit"),
    path("layer/egg-collections/<int:pk>/action/", v.egg_collection_action, name="layer_egg_collection_action"),
    path("layer/egg-collections/<int:pk>/delete/", v.egg_collection_delete, name="layer_egg_collection_delete"),

    path("layer/egg-grading/", v.egg_grading_list, name="layer_egg_grading_list"),
    path("layer/egg-grading/add/", v.egg_grading_form, name="layer_egg_grading_add"),
    path("layer/egg-grading/<int:pk>/", v.egg_grading_detail, name="layer_egg_grading_detail"),
    path("layer/egg-grading/<int:pk>/edit/", v.egg_grading_form, name="layer_egg_grading_edit"),
    path("layer/egg-grading/<int:pk>/action/", v.egg_grading_action, name="layer_egg_grading_action"),
    path("layer/egg-grading/<int:pk>/delete/", v.egg_grading_delete, name="layer_egg_grading_delete"),

    path("layer/egg-inspections/", v.egg_inspection_list, name="layer_egg_inspection_list"),
    path("layer/egg-inspections/add/", v.egg_inspection_form, name="layer_egg_inspection_add"),
    path("layer/egg-inspections/<int:pk>/", v.egg_inspection_detail, name="layer_egg_inspection_detail"),
    path("layer/egg-inspections/<int:pk>/edit/", v.egg_inspection_form, name="layer_egg_inspection_edit"),
    path("layer/egg-inspections/<int:pk>/action/", v.egg_inspection_action, name="layer_egg_inspection_action"),
    path("layer/egg-inspections/<int:pk>/delete/", v.egg_inspection_delete, name="layer_egg_inspection_delete"),

    path("layer/egg-packing/", v.egg_packing_list, name="layer_egg_packing_list"),
    path("layer/egg-packing/add/", v.egg_packing_form, name="layer_egg_packing_add"),
    path("layer/egg-packing/<int:pk>/", v.egg_packing_detail, name="layer_egg_packing_detail"),
    path("layer/egg-packing/<int:pk>/edit/", v.egg_packing_form, name="layer_egg_packing_edit"),
    path("layer/egg-packing/<int:pk>/action/", v.egg_packing_action, name="layer_egg_packing_action"),
    path("layer/egg-packing/<int:pk>/delete/", v.egg_packing_delete, name="layer_egg_packing_delete"),

    path("layer/rearing/shed-climate/", v.shed_climate, name="layer_shed_climate"),

    # reports
    path("layer/reports/flock-register/", v.flock_register_report, name="layer_flock_register_report"),
    path("layer/reports/placements/", v.placement_report, name="layer_placement_report"),
    path("layer/reports/bird-population/", v.population_report, name="layer_population_report"),
    path("layer/reports/mortality/", v.mortality_report, name="layer_mortality_report"),
    path("layer/reports/feed-consumption/", v.feed_report, name="layer_feed_report"),
    path("layer/reports/weight/", v.weight_report, name="layer_weight_report"),
    path("layer/reports/vaccinations-due/", v.vaccination_due_report, name="layer_vaccination_due_report"),
    path("layer/reports/egg-production/", v.egg_production_report, name="layer_egg_production_report"),
    path("layer/reports/egg-grading/", v.egg_grading_report, name="layer_egg_grading_report"),
    path("layer/reports/egg-stock/", v.egg_stock_report, name="layer_egg_stock_report"),
    path("layer/reports/egg-wastage/", v.egg_wastage_report, name="layer_egg_wastage_report"),
    path("layer/reports/daily-reconciliation/", v.reconciliation_report, name="layer_reconciliation_report"),

    # settings
    path("layer/workflow-settings/", v.workflow_settings, name="layer_workflow_settings"),
    path("layer/workflow-settings/user-access/update/", user_access_update, name="layer_user_access_update"),
    path("layer/workflow-settings/save/", v.workflow_settings_save, name="layer_workflow_settings_save"),
    path("layer/workflow-settings/templates/save/", v.permission_template_save, name="layer_permission_template_save"),
    path("layer/workflow-settings/templates/<int:pk>/delete/", v.permission_template_delete,
         name="layer_permission_template_delete"),
    path("layer/workflow-settings/summary/send/", v.summary_send, name="layer_summary_send"),

    # Phase 4: commercial
    path("layer/egg-rates/", v.egg_rate_list, name="layer_egg_rate_list"),
    path("layer/egg-rates/add/", v.egg_rate_form, name="layer_egg_rate_add"),
    path("layer/egg-rates/<int:pk>/edit/", v.egg_rate_form, name="layer_egg_rate_edit"),
    path("layer/egg-rates/<int:pk>/toggle-active/", v.egg_rate_toggle, name="layer_egg_rate_toggle_active"),
    path("layer/egg-rates/<int:pk>/delete/", v.egg_rate_delete, name="layer_egg_rate_delete"),
    path("layer/egg-sales/", v.egg_sale_list, name="layer_egg_sale_list"),
    path("layer/egg-sales/add/", v.egg_sale_form, name="layer_egg_sale_add"),
    path("layer/egg-sales/<int:pk>/", v.egg_sale_detail, name="layer_egg_sale_detail"),
    path("layer/egg-sales/<int:pk>/edit/", v.egg_sale_form, name="layer_egg_sale_edit"),
    path("layer/egg-sales/<int:pk>/action/", v.egg_sale_action, name="layer_egg_sale_action"),
    path("layer/egg-sales/<int:pk>/delete/", v.egg_sale_delete, name="layer_egg_sale_delete"),
    path("layer/egg-sale-returns/", v.egg_sale_return_list, name="layer_egg_sale_return_list"),
    path("layer/egg-sale-returns/add/", v.egg_sale_return_form, name="layer_egg_sale_return_add"),
    path("layer/egg-sale-returns/<int:pk>/", v.egg_sale_return_detail, name="layer_egg_sale_return_detail"),
    path("layer/egg-sale-returns/<int:pk>/edit/", v.egg_sale_return_form, name="layer_egg_sale_return_edit"),
    path("layer/egg-sale-returns/<int:pk>/action/", v.egg_sale_return_action, name="layer_egg_sale_return_action"),
    path("layer/egg-sale-returns/<int:pk>/delete/", v.egg_sale_return_delete, name="layer_egg_sale_return_delete"),
    path("layer/customer-receipts/", v.customer_receipt_list, name="layer_customer_receipt_list"),
    path("layer/customer-receipts/add/", v.customer_receipt_form, name="layer_customer_receipt_add"),
    path("layer/customer-receipts/<int:pk>/", v.customer_receipt_detail, name="layer_customer_receipt_detail"),
    path("layer/customer-receipts/<int:pk>/edit/", v.customer_receipt_form, name="layer_customer_receipt_edit"),
    path("layer/customer-receipts/<int:pk>/action/", v.customer_receipt_action, name="layer_customer_receipt_action"),
    path("layer/customer-receipts/<int:pk>/delete/", v.customer_receipt_delete, name="layer_customer_receipt_delete"),
    path("layer/spent-hen-sales/", v.bird_sale_list, name="layer_bird_sale_list"),
    path("layer/spent-hen-sales/add/", v.bird_sale_form, name="layer_bird_sale_add"),
    path("layer/spent-hen-sales/<int:pk>/", v.bird_sale_detail, name="layer_bird_sale_detail"),
    path("layer/spent-hen-sales/<int:pk>/edit/", v.bird_sale_form, name="layer_bird_sale_edit"),
    path("layer/spent-hen-sales/<int:pk>/action/", v.bird_sale_action, name="layer_bird_sale_action"),
    path("layer/spent-hen-sales/<int:pk>/delete/", v.bird_sale_delete, name="layer_bird_sale_delete"),
    path("layer/flock-closures/", v.flock_closure_list, name="layer_flock_closure_list"),
    path("layer/flock-closures/add/", v.flock_closure_form, name="layer_flock_closure_add"),
    path("layer/flock-closures/<int:pk>/", v.flock_closure_detail, name="layer_flock_closure_detail"),
    path("layer/flock-closures/<int:pk>/edit/", v.flock_closure_form, name="layer_flock_closure_edit"),
    path("layer/flock-closures/<int:pk>/action/", v.flock_closure_action, name="layer_flock_closure_action"),
    path("layer/flock-closures/<int:pk>/delete/", v.flock_closure_delete, name="layer_flock_closure_delete"),
    path("layer/reports/sales/", v.sales_report, name="layer_sales_report"),
    path("layer/reports/customer-outstanding/", v.customer_outstanding_report,
         name="layer_customer_outstanding_report"),

    # Phase 5: costing
    path("layer/expense-categories/", v.expense_category_list, name="layer_expense_category_list"),
    path("layer/expense-categories/add/", v.expense_category_form, name="layer_expense_category_add"),
    path("layer/expense-categories/<int:pk>/edit/", v.expense_category_form, name="layer_expense_category_edit"),
    path("layer/expense-categories/<int:pk>/toggle-active/", v.expense_category_toggle,
         name="layer_expense_category_toggle_active"),
    path("layer/expense-categories/<int:pk>/delete/", v.expense_category_delete, name="layer_expense_category_delete"),
    path("layer/flock-expenses/", v.flock_expense_list, name="layer_flock_expense_list"),
    path("layer/flock-expenses/add/", v.flock_expense_form, name="layer_flock_expense_add"),
    path("layer/flock-expenses/<int:pk>/", v.flock_expense_detail, name="layer_flock_expense_detail"),
    path("layer/flock-expenses/<int:pk>/edit/", v.flock_expense_form, name="layer_flock_expense_edit"),
    path("layer/flock-expenses/<int:pk>/action/", v.flock_expense_action, name="layer_flock_expense_action"),
    path("layer/flock-expenses/<int:pk>/delete/", v.flock_expense_delete, name="layer_flock_expense_delete"),
    path("layer/reports/flock-cost-ledger/", v.flock_cost_ledger_report, name="layer_flock_cost_ledger_report"),
    path("layer/reports/flock-profitability/", v.flock_profit_report, name="layer_flock_profit_report"),
    path("layer/reports/weekly-cost/", v.weekly_cost_report, name="layer_weekly_cost_report"),
    path("layer/bird-transfers/", v.bird_transfer_list, name="layer_bird_transfer_list"),
    path("layer/bird-transfers/add/", v.bird_transfer_form, name="layer_bird_transfer_add"),
    path("layer/bird-transfers/<int:pk>/", v.bird_transfer_detail, name="layer_bird_transfer_detail"),
    path("layer/bird-transfers/<int:pk>/edit/", v.bird_transfer_form, name="layer_bird_transfer_edit"),
    path("layer/bird-transfers/<int:pk>/action/", v.bird_transfer_action, name="layer_bird_transfer_action"),
    path("layer/bird-transfers/<int:pk>/delete/", v.bird_transfer_delete, name="layer_bird_transfer_delete"),
    path("layer/egg-transfers/", v.egg_transfer_list, name="layer_egg_transfer_list"),
    path("layer/egg-transfers/add/", v.egg_transfer_form, name="layer_egg_transfer_add"),
    path("layer/egg-transfers/<int:pk>/", v.egg_transfer_detail, name="layer_egg_transfer_detail"),
    path("layer/egg-transfers/<int:pk>/edit/", v.egg_transfer_form, name="layer_egg_transfer_edit"),
    path("layer/egg-transfers/<int:pk>/action/", v.egg_transfer_action, name="layer_egg_transfer_action"),
    path("layer/egg-transfers/<int:pk>/delete/", v.egg_transfer_delete, name="layer_egg_transfer_delete"),
    path("layer/stock-verifications/", v.stock_verification_list, name="layer_stock_verification_list"),
    path("layer/stock-verifications/add/", v.stock_verification_form, name="layer_stock_verification_add"),
    path("layer/stock-verifications/<int:pk>/", v.stock_verification_detail, name="layer_stock_verification_detail"),
    path("layer/stock-verifications/<int:pk>/edit/", v.stock_verification_form, name="layer_stock_verification_edit"),
    path("layer/stock-verifications/<int:pk>/action/", v.stock_verification_action, name="layer_stock_verification_action"),
    path("layer/stock-verifications/<int:pk>/delete/", v.stock_verification_delete, name="layer_stock_verification_delete"),
    path("layer/sales-orders/", v.sales_order_list, name="layer_sales_order_list"),
    path("layer/sales-orders/add/", v.sales_order_form, name="layer_sales_order_add"),
    path("layer/sales-orders/<int:pk>/", v.sales_order_detail, name="layer_sales_order_detail"),
    path("layer/sales-orders/<int:pk>/edit/", v.sales_order_form, name="layer_sales_order_edit"),
    path("layer/sales-orders/<int:pk>/action/", v.sales_order_action, name="layer_sales_order_action"),
    path("layer/sales-orders/<int:pk>/delete/", v.sales_order_delete, name="layer_sales_order_delete"),
    path("layer/egg-sales/<int:pk>/challan/", v.egg_sale_challan, name="layer_egg_sale_challan"),
    path("layer/egg-dispatches/", v.egg_dispatch_list, name="layer_egg_dispatch_list"),
    path("layer/egg-dispatches/add/", v.egg_dispatch_form, name="layer_egg_dispatch_add"),
    path("layer/egg-dispatches/<int:pk>/", v.egg_dispatch_detail, name="layer_egg_dispatch_detail"),
    path("layer/egg-dispatches/<int:pk>/edit/", v.egg_dispatch_form, name="layer_egg_dispatch_edit"),
    path("layer/egg-dispatches/<int:pk>/action/", v.egg_dispatch_action, name="layer_egg_dispatch_action"),
    path("layer/egg-dispatches/<int:pk>/delete/", v.egg_dispatch_delete, name="layer_egg_dispatch_delete"),
    path("layer/egg-dispatches/<int:pk>/challan/", v.egg_dispatch_challan, name="layer_egg_dispatch_challan"),
    path("layer/flock-budgets/", v.flock_budget_list, name="layer_flock_budget_list"),
    path("layer/flock-budgets/add/", v.flock_budget_form, name="layer_flock_budget_add"),
    path("layer/flock-budgets/<int:pk>/edit/", v.flock_budget_form, name="layer_flock_budget_edit"),
    path("layer/flock-budgets/<int:pk>/toggle-active/", v.flock_budget_toggle, name="layer_flock_budget_toggle_active"),
    path("layer/flock-budgets/<int:pk>/delete/", v.flock_budget_delete, name="layer_flock_budget_delete"),
    path("layer/reports/budget-vs-actual/", v.budget_report, name="layer_budget_report"),
    path("layer/feed-schedules/", v.feed_schedule_list, name="layer_feed_schedule_list"),
    path("layer/feed-schedules/add/", v.feed_schedule_form, name="layer_feed_schedule_add"),
    path("layer/feed-schedules/<int:pk>/edit/", v.feed_schedule_form, name="layer_feed_schedule_edit"),
    path("layer/feed-schedules/<int:pk>/toggle-active/", v.feed_schedule_toggle, name="layer_feed_schedule_toggle_active"),
    path("layer/feed-schedules/<int:pk>/delete/", v.feed_schedule_delete, name="layer_feed_schedule_delete"),
    path("layer/equipment/", v.equipment_list, name="layer_equipment_list"),
    path("layer/equipment/add/", v.equipment_form, name="layer_equipment_add"),
    path("layer/equipment/<int:pk>/edit/", v.equipment_form, name="layer_equipment_edit"),
    path("layer/equipment/<int:pk>/toggle-active/", v.equipment_toggle, name="layer_equipment_toggle_active"),
    path("layer/equipment/<int:pk>/delete/", v.equipment_delete, name="layer_equipment_delete"),
    path("layer/reports/feed-plan/", v.feed_plan_report, name="layer_feed_plan_report"),
    path("layer/narration-preview/<str:key>/", v.narration_preview, name="layer_narration_preview"),
]

# Several entries in one go, one url per tab so each follows that tab's Add right.
urlpatterns += [path(f"layer/multi/{key.replace('_', '-')}/", multi_view(key), name=f"layer_{key}_multi")
                for key in MULTI]

# Attachments: one address per record, GET / POST / DELETE (see layer/attachments.py).
urlpatterns += [path(f"layer/attachments/{key.replace('_', '-')}/<int:pk>/", attachments.document_view(key),
                     name=f"layer_{key}_attachments") for key in ATTACHMENT_DOCS]
urlpatterns += [path("layer/attachments/farm/<int:pk>/", attachments.farm_view, name="layer_farm_attachments")]
