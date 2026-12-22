# broiler/urls.py
from django.urls import path
from . import views
from . import geofence_views
from . import views_route_planner as route_planner
from . import views_farm_distance as farm_distance
from . import views_gc_payment as gc_payment
from . import views_farmer_ledger as farmer_ledger
from . import lifting_web

from .views import BranchAPI, BranchTemplateView, BroilerBatchAPI, BroilerBatchFormTemplateView, BroilerBatchTemplateView, BroilerDiseaseAPI, BroilerDiseaseTemplateView, BroilerFarmAPI, BroilerFarmShedAPI, BroilerFarmShedTemplateView, BroilerFarmTemplateView, BroilerLineAPI, BroilerLineTemplateView, FarmerAPI, FarmerGroupAPI, FarmerGroupTemplateView, RegionAPI, RegionTemplateView, SupervisorAPI, SupervisorTemplateView

urlpatterns = [
    path('farmer-group/', FarmerGroupTemplateView.as_view(), name='farmer_group'),
    path('farmer_group_list/', FarmerGroupAPI.as_view(), name='farmer_group_list'),  # For listing all farmer groups
    path('create-farmer-group/', FarmerGroupAPI.as_view(), name='farmer_group_create'),  # For creating new farmer group
    path('farmer_group/<int:id>/', FarmerGroupAPI.as_view(), name='farmer_group_edit'),  # For editing farmer group
    path('farmer_group/<int:id>/delete/', FarmerGroupAPI.as_view(), name='farmer_group_delete'), # For deleting farmer group
    path('farmer_group/<int:id>/toggle-active/', views.toggle_farmer_group_active, name='farmer_group_toggle_active'),
    path('farmer_group/<int:id>/toggle-lock/', views.toggle_farmer_group_lock, name='farmer_group_toggle_lock'),
    path('region/', RegionTemplateView.as_view(), name='region'),
    path('region_list/', RegionAPI.as_view(), name='region_list'),  # For listing all regions
    path('create-region/', RegionAPI.as_view(), name='region_create'),  # For creating new region
    path('region/<int:id>/', RegionAPI.as_view(), name='region_edit'),  # For editing region
    path('region/<int:id>/delete/', RegionAPI.as_view(), name='region_delete'), # For deleting region
    path('region/<int:id>/toggle-active/', views.toggle_region_active, name='region_toggle_active'),
    path('region/<int:id>/toggle-lock/', views.toggle_region_lock, name='region_toggle_lock'),
    path('branches/', BranchTemplateView.as_view(), name='branch_template'),
    path('branch_list/', BranchAPI.as_view(), name='branch_list'),  # For listing all branches
    path('create-branch/', BranchAPI.as_view(), name='branch_create'),  # For creating new branches
    path('branch/<int:id>/', BranchAPI.as_view(), name='branch_edit'),  # For editing branches
    path('branch/<int:id>/delete/', BranchAPI.as_view(), name='branch_delete'), # For deleting branches
    path('branch/<int:id>/toggle-active/', views.toggle_branch_active, name='branch_toggle_active'),
    path('branch/<int:id>/toggle-lock/', views.toggle_branch_lock, name='branch_toggle_lock'),
    path('branch-supervisor/', SupervisorTemplateView.as_view(), name='supervisor_template'),
    path('supervisor_list/', SupervisorAPI.as_view(), name='supervisor_list'),  # For listing all supervisor
    path('create-supervisor/', SupervisorAPI.as_view(), name='supervisor_create'),  # For creating new supervisor
    path('supervisor/<int:id>/', SupervisorAPI.as_view(), name='supervisor_edit'),  # For editing supervisor
    path('supervisor/<int:id>/delete/', SupervisorAPI.as_view(), name='supervisor_delete'), # For deleting supervisor
    path('broiler-line/', BroilerLineTemplateView.as_view(), name='broiler_line'),
    path('broiler_line_list/', BroilerLineAPI.as_view(), name='broiler_line_list'),  # For listing all broiler lines
    path('create-broiler-line/', BroilerLineAPI.as_view(), name='broiler_line_create'),  # For creating new broiler line
    path('broiler_line/<int:id>/', BroilerLineAPI.as_view(), name='broiler_line_edit'),  # For editing broiler line
    path('broiler_line/<int:id>/delete/', BroilerLineAPI.as_view(), name='broiler_line_delete'), # For deleting broiler line
    path('broiler_line/<int:id>/toggle-active/', views.toggle_broiler_line_active, name='broiler_line_toggle_active'),
    path('broiler_line/<int:id>/toggle-lock/', views.toggle_broiler_line_lock, name='broiler_line_toggle_lock'),
    path('get-branches-by-region/', views.get_branches_by_region, name='get_branches_by_region'),
    path('get-lines-by-branch/', views.get_lines_by_branch, name='get_lines_by_branch'),
    path('branch-farm/', BroilerFarmTemplateView.as_view(), name='branch_farm'),
    path('farmer/<int:id>/toggle-active/', views.farmer_toggle_active, name='farmer_toggle_active'),
    path('farmers/bulk-status/', views.farmers_bulk_status, name='farmers_bulk_status'),
    path('broiler-farm-next-code/', views.broiler_farm_next_code, name='broiler_farm_next_code'),
    path('farmer-duplicate-check/', views.farmer_duplicate_check, name='farmer_duplicate_check'),
    path('farmer-next-code/', views.farmer_next_code, name='farmer_next_code'),
    path('farms/bulk-supervisor/', views.farms_bulk_supervisor, name='farms_bulk_supervisor'),
    path('farmer_list/', FarmerAPI.as_view(), name='farmer_list'),  # For listing all farmers
    path('create-farmer/', FarmerAPI.as_view(), name='farmer_create'),  # For creating new farmer
    path('farmer/<int:id>/', FarmerAPI.as_view(), name='farmer_detail'),  # For fetching a farmer
    path('farmer/<int:id>/update/', FarmerAPI.as_view(), name='farmer_update'),  # For updating a farmer
    path('farmer/<int:id>/delete/', FarmerAPI.as_view(), name='farmer_delete'),  # For deleting a farmer
    path('broiler_farm/', BroilerFarmAPI.as_view(), name='broiler_farm_list'),
    path('broiler_farm/<int:id>/', BroilerFarmAPI.as_view(), name='broiler_farm_detail'),
    path('broiler_farm_create/', BroilerFarmAPI.as_view(), name='broiler_farm_create'),  # For creating new broiler farm
    path('broiler_farm/<int:id>/update/', BroilerFarmAPI.as_view(), name='broiler_farm_update'),  # For updating a broiler farm
    path('broiler_farm/<int:id>/delete/', BroilerFarmAPI.as_view(), name='broiler_farm_delete'), # For deleting broiler farm
    path('broiler-disease/', BroilerDiseaseTemplateView.as_view(), name='broiler_disease'),
    path('broiler_disease/', BroilerDiseaseAPI.as_view(), name='broiler_disease_list'),
    path('broiler_disease/<int:id>/', BroilerDiseaseAPI.as_view(), name='broiler_disease_detail'),
    path('create-broiler-disease/', BroilerDiseaseAPI.as_view(), name='broiler_disease_create'),  # For creating new broiler disease    
    path('daily-entry-geofence/', geofence_views.geofence_page, name='daily_entry_geofence'),
    path('daily-entry-geofence/audit/', geofence_views.geofence_audit, name='daily_entry_geofence_audit'),
    path('broiler_disease/<int:id>/update/', BroilerDiseaseAPI.as_view(), name='broiler_disease_update'),  # For updating a broiler disease
    path('broiler_disease/<int:id>/delete/', BroilerDiseaseAPI.as_view(), name='broiler_disease_delete'), # For deleting broiler disease

    path('broiler-farm-shed/', BroilerFarmShedTemplateView.as_view(), name='broiler_farm_shed'),
    path('broiler_farm_shed/', BroilerFarmShedAPI.as_view(), name='broiler_farm_shed_list'),
    path('create-broiler-farm-shed/', BroilerFarmShedAPI.as_view(), name='broiler_farm_shed_create'),
    path('broiler_farm_shed/<int:id>/', BroilerFarmShedAPI.as_view(), name='broiler_farm_shed_detail'),
    path('broiler_farm_shed/<int:id>/delete/', BroilerFarmShedAPI.as_view(), name='broiler_farm_shed_delete'),

    path('feed-phase-master/', views.FeedPhaseMasterListTemplateView.as_view(), name='feed_phase_master_list'),
    path('feed-phase-master/add/', views.FeedPhaseMasterFormTemplateView.as_view(), name='feed_phase_master_add'),
    path('feed-phase-master/<int:id>/edit/', views.FeedPhaseMasterFormTemplateView.as_view(), name='feed_phase_master_edit'),
    path('feed_phase_master_api/', views.FeedPhaseMasterAPI.as_view(), name='feed_phase_master_api_list'),
    path('feed_phase_master_api/<int:id>/', views.FeedPhaseMasterAPI.as_view(), name='feed_phase_master_api'),
    path('feed_phase_master_api/<int:id>/duplicate/', views.FeedPhaseMasterDuplicateAPI.as_view(), name='feed_phase_master_duplicate'),
    path('broiler-batch/', BroilerBatchTemplateView.as_view(), name='broiler_batch'),
    path('broiler-batch/add/', BroilerBatchFormTemplateView.as_view(),
         name='broiler_batch_add'),  # The add form, on its own page
    path('broiler_batch_list/', BroilerBatchAPI.as_view(), name='broiler_batch_list'),  # For listing all broiler batch
    path('create-batch/', BroilerBatchAPI.as_view(), name='broiler_batch_create'),
    path('create-batches/', views.broiler_batches_create,
         name='broiler_batches_create'),  # Several flocks in one save  # For creating new broiler batch
    path('broiler_batch/<int:batch_id>/shed-headroom/', views.batch_shed_headroom,
         name='batch_shed_headroom'),  # Room left in the unit this flock is in
    path('broiler_batch/farm/<int:farm_id>/open/', views.farm_open_batches,
         name='farm_open_batches'),  # What is already running on a farm
    path('broiler_batch/next-name/<int:farm_id>/', views.broiler_batch_next_name,
         name='broiler_batch_next_name'),  # The number the next batch on a farm gets
    path('broiler_batch/<int:id>/', BroilerBatchAPI.as_view(), name='broiler_batch_edit'),  # For editing broiler batch
    path('broiler_batch/<int:id>/delete/', BroilerBatchAPI.as_view(), name='broiler_batch_delete'), # For deleting broiler batch
    path('get-supervisors/', views.get_supervisors, name='get_supervisors'),

    path('daily-entry/', views.DailyEntryListTemplateView.as_view(), name='daily_entry_list'),
    path('daily-entry/add/', views.DailyEntryFormTemplateView.as_view(), name='daily_entry_add'),
    path('daily-entry/<int:id>/edit/', views.DailyEntryFormTemplateView.as_view(), name='daily_entry_edit'),
    path('daily-entry/<int:id>/request-edit/', views.DailyEntryFormTemplateView.as_view(),
         {'request_mode': True}, name='daily_entry_request_change'),
    path('daily_entry_api/', views.DailyEntryAPI.as_view(), name='daily_entry_api_list'),
    path('daily_entry_api/group-delete/', views.daily_entry_group_delete, name='daily_entry_group_delete'),
    path('daily_entry_api/<int:id>/', views.DailyEntryAPI.as_view(), name='daily_entry_api'),
    path('daily-entry/<int:id>/attachments/', views.daily_entry_attachments, name='daily_entry_attachments'),
    path('daily-entry/farm-lookup/', views.daily_entry_farm_lookup, name='daily_entry_farm_lookup'),
    path('daily-entry/stock-lookup/', views.daily_entry_stock_lookup, name='daily_entry_stock_lookup'),

    path('daily-entry/single/', views.SingleBatchDailyEntryListTemplateView.as_view(), name='daily_entry_single_list'),
    path('daily-entry/single/add/', views.SingleBatchDailyEntryFormTemplateView.as_view(), name='daily_entry_single_add'),
    path('daily-entry/single/<int:id>/edit/', views.SingleBatchDailyEntryFormTemplateView.as_view(),
         name='daily_entry_single_edit'),
    path('daily-entry/single/<int:id>/request-edit/', views.SingleBatchDailyEntryFormTemplateView.as_view(),
         {'request_mode': True}, name='daily_entry_single_request_change'),

    path('medicine-entry/', views.MedicineEntryListTemplateView.as_view(), name='medicine_entry_list'),
    path('medicine-entry/add/', views.MedicineEntryFormTemplateView.as_view(), name='medicine_entry_add'),
    path('medicine_entry_api/', views.MedicineEntryAPI.as_view(), name='medicine_entry_api_list'),
    path('medicine_entry_api/group-delete/', views.medicine_entry_group_delete, name='medicine_entry_group_delete'),
    path('medicine_entry_api/<int:id>/', views.MedicineEntryAPI.as_view(), name='medicine_entry_api'),
    path('medicine-entry/<int:id>/attachments/', views.medicine_entry_attachments, name='medicine_entry_attachments'),
    path('medicine-entry/farm-lookup/', views.medicine_entry_farm_lookup, name='medicine_entry_farm_lookup'),
    path('medicine-entry/item-lookup/', views.medicine_entry_item_lookup, name='medicine_entry_item_lookup'),
    path('medicine-entry/stock-lookup/', views.medicine_entry_stock_lookup, name='medicine_entry_stock_lookup'),

    path('bird-sale/', views.BirdSaleListTemplateView.as_view(), name='bird_sale_list'),
    path('bird-sale/add/', views.BirdSaleFormTemplateView.as_view(), name='bird_sale_add'),
    path('bird-sale/<int:id>/edit/', views.BirdSaleFormTemplateView.as_view(), name='bird_sale_edit'),
    path('bird-sale/<int:id>/request-edit/', views.BirdSaleFormTemplateView.as_view(),
         {'request_mode': True}, name='bird_sale_request_change'),
    path('bird_sale_api/', views.BirdSaleAPI.as_view(), name='bird_sale_api_list'),
    path('bird_sale_api/<int:id>/', views.BirdSaleAPI.as_view(), name='bird_sale_api'),
    path('bird-sale/next-no/', views.next_transaction_no, name='next_transaction_no'),
    path('bird-sale/farm-lookup/', views.bird_sale_farm_lookup, name='bird_sale_farm_lookup'),
    path('bird-sale/<int:id>/photos/', views.bird_sale_photos, name='bird_sale_photos'),

    path('lifting/', lifting_web.lifting_list, name='ready_bird_lifting_list'),
    path('lifting/new/', lifting_web.lifting_form, name='ready_bird_lifting_add'),
    path('lifting/<int:id>/', lifting_web.lifting_form, name='ready_bird_lifting_detail'),
    path('lifting/<int:id>/print/', lifting_web.lifting_print, name='ready_bird_lifting_print'),

    path('bird-sale-receipt/', views.BirdSaleReceiptListTemplateView.as_view(), name='bird_sale_receipt_list'),
    path('bird-sale-receipt/add/', views.BirdSaleReceiptFormTemplateView.as_view(), name='bird_sale_receipt_add'),
    path('bird-sale-receipt/<int:id>/edit/', views.BirdSaleReceiptFormTemplateView.as_view(), name='bird_sale_receipt_edit'),
    path('bird-sale-receipt/<int:id>/request-edit/', views.BirdSaleReceiptFormTemplateView.as_view(),
         {'request_mode': True}, name='bird_sale_receipt_request_change'),
    path('bird_sale_receipt_api/', views.BirdSaleReceiptAPI.as_view(), name='bird_sale_receipt_api_list'),
    path('bird_sale_receipt_api/<int:id>/', views.BirdSaleReceiptAPI.as_view(), name='bird_sale_receipt_api'),
    path('bird-sale-receipt/balance-lookup/', views.bird_sale_receipt_balance_lookup, name='bird_sale_receipt_balance_lookup'),
    path('bird-sale-receipt/<int:id>/attachments/', views.bird_sale_receipt_attachments, name='bird_sale_receipt_attachments'),

    path('broiler-report/', views.broiler_batch_report, name='broiler_batch_report'),
    path('production-pl-report/', views.production_pl_report,
         name='production_pl_report'),
    path('production-cost-report/', views.production_cost_report,
         name='production_cost_report'),
    path('production-pl-report/<int:batch_id>/entry/',
         views.production_pl_entry_save, name='production_pl_entry_save'),
    path('chicks-placement-report/', views.chicks_placement_report, name='chicks_placement_report'),
    path('feed-dispatch-stock-report/', views.feed_dispatch_stock_report, name='feed_dispatch_stock_report'),
    path('live-flock-summary/', views.live_flock_summary_report, name='live_flock_summary_report'),
    path('day-record-report/', views.day_record_report, name='day_record_report'),
    path('farm-detailed-daily-entry-report/', views.farm_detailed_daily_entry_report, name='farm_detailed_daily_entry_report'),
    path('lifting-report/', views.lifting_report, name='lifting_report'),
    path('activity-log/', views.activity_log, name='activity_log'),
    path('activity-log/data/', views.activity_log_api, name='activity_log_api'),
    path('farmer-farm-report/', views.farmer_farm_report,
         name='farmer_farm_report'),
    path('batch-wise-feed-scheduling-report/', views.batch_wise_feed_scheduling_report, name='batch_wise_feed_scheduling_report'),
    path('batch-daily-card-report/', views.broiler_batch_daily_card_report, name='broiler_batch_daily_card_report'),
    path('gc-realization-report/', views.gc_realization_report, name='gc_realization_report'),

    # --- Farm Map & Route Planner -------------------------------------------
    # The page, then the endpoints it talks to. Kept together and named for
    # what they answer rather than for their verbs, matching the rest of this
    # file.
    # Tools & Utilities > Farm Distance Finder
    path('farm-distance-finder/', farm_distance.farm_distance_finder,
         name='farm_distance_finder'),
    path('farm-distance-finder/farms/', farm_distance.farm_distance_farms,
         name='farm_distance_farms'),
    path('farm-distance-finder/search/', farm_distance.farm_distance_search,
         name='farm_distance_search'),
    path('farm-distance-finder/reverse/', farm_distance.farm_distance_reverse,
         name='farm_distance_reverse'),
    path('farm-distance-finder/calculate/', farm_distance.farm_distance_calculate,
         name='farm_distance_calculate'),
    path('farm-distance-finder/compare/', farm_distance.farm_distance_compare,
         name='farm_distance_compare'),
    path('farm-distance-finder/matrix/', farm_distance.farm_distance_matrix,
         name='farm_distance_matrix'),
    path('farm-distance-finder/export/', farm_distance.farm_distance_export,
         name='farm_distance_export'),
    path('farm-distance-finder/points/', farm_distance.farm_distance_point_list,
         name='farm_distance_point_list'),
    path('farm-distance-finder/points/add/', farm_distance.farm_distance_point_create,
         name='farm_distance_point_create'),
    path('farm-distance-finder/points/<int:point_id>/edit/', farm_distance.farm_distance_point_edit,
         name='farm_distance_point_edit'),
    path('farm-distance-finder/points/<int:point_id>/delete/', farm_distance.farm_distance_point_delete,
         name='farm_distance_point_delete'),
    path('farm-map-planner/', route_planner.farm_map_planner,
         name='farm_map_planner'),
    path('farm-map-planner/data/', route_planner.farm_map_data,
         name='farm_map_data'),
    path('farm-map-planner/farm/<int:farm_id>/batch/', route_planner.farm_map_batch,
         name='farm_map_batch'),
    path('farm-map-planner/calculate/', route_planner.farm_route_calculate,
         name='farm_route_calculate'),
    path('farm-map-planner/save/', route_planner.farm_route_save,
         name='farm_route_save'),
    # Saved rounds, and the journeys they were driven as.
    path('farm-routes/today/', route_planner.my_route_today,
         name='my_route_today'),
    path('farm-routes/', route_planner.route_history, name='route_history'),
    path('farm-route-reports/', route_planner.route_reports, name='route_reports'),
    path('farm-routes/<int:route_id>/', route_planner.route_detail,
         name='route_detail'),
    path('farm-routes/<int:route_id>/start-trip/', route_planner.route_start_trip,
         name='route_start_trip'),
    path('farm-routes/<int:route_id>/check-in/', route_planner.route_check_in,
         name='route_check_in'),
    path('farm-routes/<int:route_id>/check-out/', route_planner.route_check_out,
         name='route_check_out'),
    path('farm-routes/<int:route_id>/update/', route_planner.route_update,
         name='route_update'),
    path('farm-routes/<int:route_id>/delete/', route_planner.route_delete,
         name='route_delete'),
    path('farm-routes/<int:route_id>/duplicate/', route_planner.route_duplicate,
         name='route_duplicate'),
    path('farm-routes/<int:route_id>/recalculate/', route_planner.route_recalculate,
         name='route_recalculate'),
    path('farm-route-templates/', route_planner.route_templates_list,
         name='route_templates_list'),
    path('farm-route-templates/save/', route_planner.route_save_as_template,
         name='route_save_as_template'),
    path('farm-route-templates/<int:route_id>/load/', route_planner.route_load_template,
         name='route_load_template'),
    path('farm-map-planner/live-supervisors/', route_planner.supervisor_live_positions,
         name='supervisor_live_positions'),
    path('farm-map-planner/auto-suggest/', route_planner.auto_suggest_farms,
         name='auto_suggest_farms'),
    path('farm-map-planner/distances/', route_planner.farm_distances_from_start,
         name='farm_distances_from_start'),
    path('farm-visit-analytics/', route_planner.visit_analytics,
         name='visit_analytics'),
    path('farm-visit-analytics/data/', route_planner.visit_analytics_data,
         name='visit_analytics_data'),
    path('gc-realization-report/scheme/<int:scheme_id>/medicine-cost/',
         views.gc_realization_medicine_cost_save, name='gc_realization_medicine_cost_save'),

    path('chicks-placement/', views.ChicksPlacementListTemplateView.as_view(), name='chicks_placement_list'),
    path('chicks-placement/add/', views.ChicksPlacementFormTemplateView.as_view(), name='chicks_placement_add'),

    path('farmer-farm-setup-request/', views.FarmerFarmSetupRequestListTemplateView.as_view(),
         name='farmer_farm_setup_request_list'),
    path('farmer-farm-setup-request/add/', views.FarmerFarmSetupRequestFormTemplateView.as_view(),
         name='farmer_farm_setup_request_add'),
    path('farmer-farm-setup-request/<int:id>/edit/', views.FarmerFarmSetupRequestFormTemplateView.as_view(),
         name='farmer_farm_setup_request_edit'),
    path('farmer-farm-setup-request-api/', views.FarmerFarmSetupRequestAPI.as_view(),
         name='farmer_farm_setup_request_api'),
    path('farmer-farm-setup-request-api/<int:id>/', views.FarmerFarmSetupRequestAPI.as_view(),
         name='farmer_farm_setup_request_api_detail'),
    path('farmer-farm-setup-request/<int:id>/approve/', views.farmer_farm_setup_request_approve,
         name='farmer_farm_setup_request_approve'),
    path('farmer-farm-setup-request/<int:id>/clear-location/', views.farmer_farm_setup_request_clear_location,
         name='farmer_farm_setup_request_clear_location'),
    path('farmer-farm-setup-request/<int:id>/reject/', views.farmer_farm_setup_request_reject,
         name='farmer_farm_setup_request_reject'),
    path('farmer-farm-setup-request/<int:id>/attachments/', views.farmer_farm_setup_request_attachments,
         name='farmer_farm_setup_request_attachments'),

    path('bird-category/', views.BirdCategoryTemplateView.as_view(), name='bird_category'),
    path('bird_category_list/', views.BirdCategoryAPI.as_view(), name='bird_category_list'),
    path('create-bird-category/', views.BirdCategoryAPI.as_view(), name='bird_category_create'),
    path('bird_category/<int:id>/', views.BirdCategoryAPI.as_view(), name='bird_category_edit'),
    path('bird_category/<int:id>/delete/', views.BirdCategoryAPI.as_view(), name='bird_category_delete'),
    path('bird_category/<int:id>/toggle-active/', views.toggle_bird_category_active, name='bird_category_toggle_active'),

    path('breed/', views.BreedTemplateView.as_view(), name='breed'),
    path('breed_list/', views.BreedAPI.as_view(), name='breed_list'),  # For listing all breeds
    path('create-breed/', views.BreedAPI.as_view(), name='breed_create'),  # For creating new breed
    path('breed/<int:id>/', views.BreedAPI.as_view(), name='breed_edit'),  # For editing breed
    path('breed/<int:id>/delete/', views.BreedAPI.as_view(), name='breed_delete'),  # For deleting breed
    path('breed/<int:id>/toggle-active/', views.toggle_breed_active, name='breed_toggle_active'),
    path('breed/<int:id>/toggle-lock/', views.toggle_breed_lock, name='breed_toggle_lock'),

    path('breed-standard/', views.BreedStandardTemplateView.as_view(), name='breed_standard'),
    path('breed_standard_list/', views.BreedStandardAPI.as_view(), name='breed_standard_list'),  # Grouped by breed
    path('save-breed-standard/', views.save_breed_standard, name='breed_standard_save'),  # Create/replace a breed's curve
    path('breed-standard/breed/<int:breed_id>/', views.breed_standard_by_breed, name='breed_standard_by_breed'),  # Rows for edit
    path('breed_standard/<int:id>/', views.BreedStandardAPI.as_view(), name='breed_standard_detail'),
    path('breed_standard/<int:id>/delete/', views.BreedStandardAPI.as_view(), name='breed_standard_delete'),
    path('breed_standard/<int:id>/toggle-active/', views.toggle_breed_standard_active, name='breed_standard_toggle_active'),
    path('breed_standard/<int:id>/toggle-lock/', views.toggle_breed_standard_lock, name='breed_standard_toggle_lock'),

    path('growing-charge/', views.GrowingChargeSchemeTemplateView.as_view(), name='growing_charge'),
    path('growing_charge_list/', views.GrowingChargeSchemeAPI.as_view(), name='growing_charge_list'),
    path('create-growing-charge/', views.GrowingChargeSchemeAPI.as_view(), name='growing_charge_create'),
    path('growing_charge/<int:id>/', views.GrowingChargeSchemeAPI.as_view(), name='growing_charge_edit'),
    path('growing_charge/<int:id>/delete/', views.GrowingChargeSchemeAPI.as_view(), name='growing_charge_delete'),
    path('growing_charge/<int:id>/toggle-active/', views.toggle_growing_charge_active, name='growing_charge_toggle_active'),
    path('growing_charge/<int:id>/toggle-lock/', views.toggle_growing_charge_lock, name='growing_charge_toggle_lock'),
    path('growing_charge/<int:id>/duplicate/', views.growing_charge_duplicate, name='growing_charge_duplicate'),

    # Farmer Growing Charge Settlement / Batch Closing
    path('gc-settlement/', views.GCSettlementTemplateView.as_view(), name='gc_settlement'),
    # Farmer GC Payment — paying the farmer what the settlement said they were owed.
    path('gc-payment/', gc_payment.farmer_gc_payment, name='farmer_gc_payment'),
    path('gc-payment/add/', gc_payment.farmer_gc_payment_add, name='farmer_gc_payment_add'),
    path('gc-payment/<int:id>/edit/', gc_payment.farmer_gc_payment_edit,
         name='farmer_gc_payment_edit'),
    path('gc-payment/<int:id>/delete/', gc_payment.farmer_gc_payment_delete,
         name='farmer_gc_payment_delete'),
    path('gc_payment_api/', gc_payment.farmer_gc_payment_api, name='farmer_gc_payment_api'),
    path('gc_payment_batches/', gc_payment.farmer_gc_payment_batches,
         name='farmer_gc_payment_batches'),
    path('gc_payment_gc_amount/', gc_payment.farmer_gc_payment_gc_amount,
         name='farmer_gc_payment_gc_amount'),
    path('gc-payment/<int:id>/attachments/', gc_payment.farmer_gc_payment_attachments,
         name='farmer_gc_payment_attachments'),
    path('farmer-ledger-report/', farmer_ledger.farmer_ledger_report,
         name='farmer_ledger_report'),
    path('farmer-reconciliation-report/', farmer_ledger.farmer_reconciliation_report,
         name='farmer_reconciliation_report'),
    path('gc_settlement_batches/', views.gc_settlement_batches, name='gc_settlement_batches'),
    path('gc_settlement_schemes/', views.gc_settlement_schemes, name='gc_settlement_schemes'),
    path('gc_settlement_autofill/', views.gc_settlement_autofill_api, name='gc_settlement_autofill'),
    path('gc_settlement_list/', views.GCSettlementAPI.as_view(), name='gc_settlement_list'),
    path('create-gc-settlement/', views.GCSettlementAPI.as_view(), name='gc_settlement_create'),
    path('gc_settlement/<int:id>/', views.GCSettlementAPI.as_view(), name='gc_settlement_detail'),
    path('gc_settlement/<int:id>/delete/', views.GCSettlementAPI.as_view(), name='gc_settlement_delete'),
    path('gc_settlement/<int:id>/recalculate/', views.gc_settlement_recalculate,
         name='gc_settlement_recalculate'),
    path('gc_settlement/<int:id>/toggle-lock/', views.gc_settlement_toggle_lock,
         name='gc_settlement_toggle_lock'),
    path('gc_settlement/<int:id>/attachments/', views.gc_settlement_attachments,
         name='gc_settlement_attachments'),
    path('gc_settlement/<int:id>/print/', views.gc_settlement_print, name='gc_settlement_print'),

    path('farm-location-capture/', views.farm_location_capture_list, name='farm_location_capture_list'),
    path('farm-location-capture/add/', views.farm_location_capture_add, name='farm_location_capture_add'),
    path('farm-location-capture/<int:id>/edit/', views.farm_location_capture_edit, name='farm_location_capture_edit'),
    path('farm-location-capture/<int:id>/request-edit/', views.farm_location_capture_edit,
         {'request_mode': True}, name='farm_location_capture_request_change'),
    path('farm-location-capture/<int:id>/complete/', views.farm_location_capture_complete, name='farm_location_capture_complete'),
    path('farm-location-capture/<int:id>/clear/', views.farm_location_capture_clear, name='farm_location_capture_clear'),
    path('farm-location-capture/<int:id>/delete/', views.farm_location_capture_delete, name='farm_location_capture_delete'),
    path('farm_location_capture_api/', views.farm_location_capture_api, name='farm_location_capture_api'),
    path('farm-capture-file/<int:id>/delete/', views.farm_capture_file_delete, name='farm_capture_file_delete'),
]
