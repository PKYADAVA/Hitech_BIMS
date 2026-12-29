"""Root URLconf for the mobile API (mounted at ``/api/v1/``).

One shared :class:`DefaultRouter` collects every domain's resources: each domain
app exposes a ``register(router)`` function (see ``broiler/api.py`` /
``hatchery/api.py``) that this module calls. Adding a whole new domain to the
mobile API is therefore a two-line change here plus that domain's ``api.py`` —
no per-endpoint URL wiring.
"""
from __future__ import annotations

from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter

from api.duplicate_api import DuplicateCheckView
from account.api import register as register_account
from account.api_write import write_urls as account_write_urls
from account.models import ChartOfAccount
from api.serializers import serializer_factory
from inventory.api import (AdjustmentStockLookupView, FarmBatchListView, StockTransferFarmNeedView,
                           StockTransferHistoryView, StockTransferItemLookupView,
                           StockTransferStockLookupView)
from broiler.api import BirdReceiptFilesView, BirdReceiptFiltersView, BirdSaleFiltersView, LiftingFiltersView
from broiler.api import ChicksPlacementFilesView, ChicksPlacementFiltersView
from hatchery.api import FILE_VIEWS as HATCHERY_FILE_VIEWS
from inventory.api import FILE_VIEWS as INVENTORY_FILE_VIEWS
from purchase.api import FILE_VIEWS as PURCHASE_FILE_VIEWS
from purchase.api import GeneralPurchaseFiltersView
from broiler.api import (GCPaymentFilesView, GCPaymentFiltersView, GCSettlementFilesView,
                         GCSettlementFiltersView)
from broiler.api import (DailyEntryDiseasesView, DailyEntryFilesView, DailyEntryFiltersView, MedicineEntryFilesView,
                         MedicineEntryFiltersView)
from broiler.api import FarmCaptureFiltersView, SetupRequestFilesView, SetupRequestFiltersView
from broiler.api import (
    BatchShedLookupView,
    BirdSaleFarmLookupView,
    ChickItemListView,
    FeedItemListView,
    ChicksSourceListView,
    DailyEntryLookupView,
    DailyEntryStockLookupView,
    FarmsForCaptureView,
    MedicineItemLookupView,
    ReceiptLookupView,
    MedicineStockLookupView,
    ReverseGeocodeView,
)
from broiler.api import register as register_broiler
from broiler.api_write import write_urls as broiler_write_urls
from broiler.api_finder import finder_urls as broiler_finder_urls
from broiler.api_planner import planner_urls as broiler_planner_urls
from broiler.api_route import route_urls as broiler_route_urls
from broiler.api_route_screens import route_screen_urls as broiler_route_screen_urls
from hatchery.api import ChangeRequestCreateView, ChangeRequestReviewView, TraySettingLookupView
from alerthub.mobile_api import register as register_alert_rules
from environmental_monitoring.api import register as register_environmental
from hatchery.api import register as register_hatchery
from hatchery.api_write import write_urls as hatchery_write_urls
from inventory.api import register as register_inventory
from inventory.api_write import write_urls as inventory_write_urls
from inventory.models import Item, Warehouse
from hr.api import register as register_hr
from layer.api import layer_urls
from hr.api_write import write_urls as hr_write_urls
from tracking.api_phone import AppTrackingPointsView, AppTrackingStatusView
from purchase.api import register as register_purchase
from purchase.api_write import write_urls as purchase_write_urls
from picklist.api import PicklistFieldConfigView
from sales.api import CustomerBalanceView
from sales.api import FILE_VIEWS as SALES_FILE_VIEWS
from user.api import (AppVersionView, DashboardPanelsView, DashboardWidgetsView,
                      FieldTeamFarmsView, FieldTeamRouteView, FieldTeamSyncView, FieldTeamView,
                      MobileReportLinkView,
                      RoleMobileModuleView, RoleModuleView, RolesAccessView, RoleView,
                      UserCreateView, UserRolesView)
from user.api import register as register_user
from sales.api import register as register_sales
from sales.api_write import write_urls as sales_write_urls
from notification.api import (
    DeviceRegisterView,
    DeviceTestView,
    SmsDocSourcesView,
    SmsMessageRetryView,
    SmsPartiesView,
    SmsSettingsSerializer,
    SmsTemplateSendView,
    SmsTemplateSerializer,
    WhatsappTemplateSerializer,
    SmsTransactionPreviewView,
    SmsTransactionSendView,
)
from notification.api_phone import (BirdReceiptWhatsappView, BirdSaleWhatsappView,
                                    ChickReceiptWhatsappView, ChickSaleWhatsappView,
                                    DeliveryChallanWhatsappView)
from notification.api_phone_sms import (SmsHistoryView, SmsSettingsPhoneView,
                                        SmsSettingsTestView, SmsTemplateOptionsView,
                                        SmsTransactionDocumentsView, SmsTransactionOptionsView)
from notification.api_phone_whatsapp import (WhatsappContactCheckView, WhatsappContactsView,
                                             WhatsappMediaLinkView, WhatsappReplyView,
                                             WhatsappSettingsPhoneView,
                                             WhatsappSettingsTestView,
                                             WhatsappSyncContactView, WhatsappThreadView,
                                             WhatsappHistoryRefreshAllView,
                                             WhatsappHistoryRefreshView,
                                             WhatsappHistoryRetryView, WhatsappHistoryView,
                                             WhatsappTemplateOptionsView,
                                             WhatsappTemplateSendView,
                                             WhatsappTransactionDocumentsView,
                                             WhatsappTransactionOptionsView,
                                             WhatsappTransactionSendView)
from notification.models import (SmsMessage, SmsSettings, SmsTemplate, WhatsappMessage,
                                 WhatsappTemplate)
from purchase.models import Supplier
from sales.models import Customer

from .auth import (
    ChangePasswordView,
    LoginView,
    LogoutView,
    MeView,
    PermissionsView,
    RefreshView,
)
from .health import HealthView, ReadyView
from .search import GlobalSearchView
from .reports import (
    BatchSummaryReportView,
    ChickSaleReportView,
    CustomerListReportView,
    CustomerReceiptReportView,
    FarmerLedgerReportView,
    FarmerReconciliationReportView,
    PettyCashStatementReportView,
    PettyExpenseReportView,
    TransferChargesReportView,
    SupplierListReportView,
    ChicksPlacementReportView,
    DayRecordReportView,
    DeliveryChallanReportView,
    EggIntakeReportView,
    FeedDispatchReportView,
    HatchPerformanceReportView,
    IncubationReportView,
    LiftingReportView,
    LiveFlockReportView,
    DailyAttendanceReportView,
    TeamAttendanceReportView,
    AttendanceRegisterReportView,
    LeaveRegisterReportView,
    PayrollRegisterReportView,
    EmployeeMasterReportView,
    MortalityTrendReportView,
)
from .monitoring import MobileEventsView
from .stats import StatsOverviewView
from .sync import SyncHeartbeatView
from .viewsets import register_model

app_name = "api"

router = DefaultRouter()
register_broiler(router)
register_hatchery(router)
register_environmental(router)
register_alert_rules(router)
register_account(router)
register_inventory(router)
register_sales(router)
register_purchase(router)
register_hr(router)
register_user(router)


def _only_bank_cash(queryset, value):
    """Narrow the accounts list to the Bank/Cash master ledgers (the web's own
    ``bank_cash_accounts()``), when the caller passes ``bank_cash=1``."""
    if value.lower() not in ("1", "true", "yes"):
        return queryset
    from account.services.bank_cash import bank_cash_accounts
    return queryset.filter(id__in=bank_cash_accounts().values("id"))


def register_shared(router: DefaultRouter) -> None:
    """Cross-app reference data used as FK pickers by multiple domains."""
    register_model(router, "items", Item, read_only=True,
                   search_fields=["item_code", "description"], ordering=["item_code"])
    register_model(router, "warehouses", Warehouse, read_only=True,
                   search_fields=["code", "name"], ordering=["name"])
    register_model(router, "customers", Customer, read_only=True,
                   search_fields=["code", "name"], ordering=["name"])
    register_model(router, "suppliers", Supplier, read_only=True,
                   search_fields=["code", "name"], ordering=["name"])
    register_model(router, "accounts", ChartOfAccount, read_only=True,
                   search_fields=["code", "description"], ordering=["code"],
                   # ?bank_cash=1 -> only the Bank/Cash master ledgers, which is
                   # all the web offers for a Pay / Receipt Account. Without it a
                   # clerk could post a receipt into a group head like "Assets".
                   extra_filters={"bank_cash": _only_bank_cash})


def register_sms(router: DefaultRouter) -> None:
    """SMS management (notification app): templates, message history, settings."""
    # Templates are fully manageable (create/edit/delete/toggle active).
    register_model(router, "sms/templates", SmsTemplate, serializer=SmsTemplateSerializer,
                   search_fields=["key", "name", "module", "transaction"],
                   ordering=["module", "name"])
    # History is a read-only log (writes happen via send/retry actions).
    register_model(router, "sms/messages", SmsMessage, read_only=True,
                   search_fields=["party_name", "mobile", "document_no"], cursor=True)
    # Gateway settings — editable; api_key is write-only (never returned on read).
    register_model(router, "sms/settings", SmsSettings, serializer=SmsSettingsSerializer)

    # WhatsApp: templates are added and edited as on the web page (the wording itself is
    # owned by Meta); the history is a log. The gateway's raw reply and the request context
    # are left out of this list -- the History screen asks the web view for them.
    register_model(router, "whatsapp/templates", WhatsappTemplate,
                   serializer=WhatsappTemplateSerializer,
                   search_fields=["key", "name", "module", "transaction", "template_name"],
                   ordering=["module", "name"])
    register_model(router, "whatsapp/messages", WhatsappMessage, read_only=True,
                   serializer=serializer_factory(
                       WhatsappMessage, exclude=["gateway_response", "api_request", "ip_address"]),
                   search_fields=["party_name", "mobile", "document_no", "template_name"], cursor=True)


register_shared(router)
register_sms(router)

auth_patterns = [
    path("login", LoginView.as_view(), name="login"),
    path("refresh", RefreshView.as_view(), name="refresh"),
    path("logout", LogoutView.as_view(), name="logout"),
    path("me", MeView.as_view(), name="me"),
    path("permissions", PermissionsView.as_view(), name="permissions"),
    path("change-password", ChangePasswordView.as_view(), name="change-password"),
]

urlpatterns = [
    path("health", HealthView.as_view(), name="health"),
    path("ready", ReadyView.as_view(), name="ready"),
    path("search", GlobalSearchView.as_view(), name="search"),
    # "Is this already on the books?" for the phone's entry screens: the website's rules, advisory.
    path("duplicate-check/<str:key>", DuplicateCheckView.as_view(), name="duplicate-check"),
    # OpenAPI schema + interactive docs (source of the generated mobile client).
    path("schema", SpectacularAPIView.as_view(), name="schema"),
    path("docs", SpectacularSwaggerView.as_view(url_name="api:schema"), name="docs"),
    path("auth/", include((auth_patterns, "auth"))),
    path("stats/overview", StatsOverviewView.as_view(), name="stats-overview"),
    # The same five widgets home.html's own dashboard-widgets fetch renders,
    # for the phone's dashboard — same tab gate, same Dashboard Access config.
    path("dashboard-widgets", DashboardWidgetsView.as_view(), name="dashboard-widgets"),
    path("dashboard-panels", DashboardPanelsView.as_view(), name="dashboard-panels"),
    path("field-team", FieldTeamView.as_view(), name="field-team"),
    path("field-team/route", FieldTeamRouteView.as_view(), name="field-team-route"),
    path("field-team/farms", FieldTeamFarmsView.as_view(), name="field-team-farms"),
    path("field-team/sync", FieldTeamSyncView.as_view(), name="field-team-sync"),
    # Sideload update check — deliberately open (see AppVersionView).
    path("app-version", AppVersionView.as_view(), name="app-version"),
    path("mobile-report-link", MobileReportLinkView.as_view(), name="mobile-report-link"),
    # The phone reporting what it is still holding, for the admin monitor.
    path("sync/heartbeat", SyncHeartbeatView.as_view(), name="sync-heartbeat"),
    # The phone reporting errors and slow requests, scrubbed, for the admin.
    path("monitoring/events", MobileEventsView.as_view(), name="monitoring-events"),
    # What a customer owes, for a form raising a document against them.
    path("sales/customer-balance", CustomerBalanceView.as_view(),
         name="sales-customer-balance"),
    *[path(f"sales/{register}/<int:pk>/attachments", view.as_view(),
           name=f"sales-{register}-attachments")
      for register, view in SALES_FILE_VIEWS.items()],
    # Bird Sale form: farm → active batch + owning farmer (declared before router).
    path("broiler/farm-lookup", BirdSaleFarmLookupView.as_view(), name="broiler-farm-lookup"),
    # Medicine/Vaccine Consumption: the two columns the phone form was missing.
    # A pin as an address, proxied so the phone gets what the browser gets.
    path("geo/reverse", ReverseGeocodeView.as_view(), name="geo-reverse"),
    # Bird Receipt: ledger balance + the codes each payment mode allows.
    path("broiler/receipt-lookup", ReceiptLookupView.as_view(),
         name="broiler-receipt-lookup"),
    path("broiler/medicine-item-lookup", MedicineItemLookupView.as_view(),
         name="broiler-medicine-item-lookup"),
    # Batch Creation: the chosen farm's sheds, with the occupied ones flagged.
    path("broiler/batch-sheds", BatchShedLookupView.as_view(),
         name="broiler-batch-sheds"),
    path("broiler/medicine-stock-lookup", MedicineStockLookupView.as_view(),
         name="broiler-medicine-stock-lookup"),
    # Daily Entry form: the above plus feed phase, breed standards and live birds.
    path("broiler/daily-entry-lookup", DailyEntryLookupView.as_view(),
         name="broiler-daily-entry-lookup"),
    path("broiler/daily-entry-stock", DailyEntryStockLookupView.as_view(),
         name="broiler-daily-entry-stock"),
    # Add Capture's farm picker: only farms with no capture on record yet.
    path("broiler/farms-for-capture", FarmsForCaptureView.as_view(),
         name="broiler-farms-for-capture"),
    # Stock Transfer row lookups — the UOM/price of an item, and what is
    # actually at the source location on the row's date.
    path("inventory/stock-transfer-item", StockTransferItemLookupView.as_view(),
         name="inventory-stock-transfer-item"),
    path("inventory/stock-transfer-farm-need", StockTransferFarmNeedView.as_view(),
         name="inventory-stock-transfer-farm-need"),
    path("inventory/stock-transfer-stock", StockTransferStockLookupView.as_view(),
         name="inventory-stock-transfer-stock"),
    path("inventory/stock-transfers/<int:pk>/history", StockTransferHistoryView.as_view(),
         name="inventory-stock-transfer-history"),
    path("inventory/adjustment-stock", AdjustmentStockLookupView.as_view(),
         name="inventory-adjustment-stock"),
    path("inventory/farm-batches", FarmBatchListView.as_view(), name="inventory-farm-batches"),
    # Chicks Placement form: the two pickers the phone has no list endpoint for.
    path("broiler/chicks-sources", ChicksSourceListView.as_view(), name="broiler-chicks-sources"),
    path("broiler/chick-items", ChickItemListView.as_view(), name="broiler-chick-items"),
    path("broiler/feed-items", FeedItemListView.as_view(), name="broiler-feed-items"),
    # Hatch Entry form: tray setting → dates + source purchase figures.
    path("hatchery/tray-setting-lookup", TraySettingLookupView.as_view(), name="hatchery-tray-setting-lookup"),
    path("reports/live-flock", LiveFlockReportView.as_view(), name="report-live-flock"),
    path("reports/mortality-trend", MortalityTrendReportView.as_view(), name="report-mortality-trend"),
    path("reports/batch-summary", BatchSummaryReportView.as_view(), name="report-batch-summary"),
    path("reports/chicks-placement", ChicksPlacementReportView.as_view(), name="report-chicks-placement"),
    path("reports/feed-dispatch", FeedDispatchReportView.as_view(), name="report-feed-dispatch"),
    path("reports/day-record", DayRecordReportView.as_view(), name="report-day-record"),
    path("reports/lifting", LiftingReportView.as_view(), name="report-lifting"),
    path("reports/hatch-performance", HatchPerformanceReportView.as_view(), name="report-hatch-performance"),
    path("reports/egg-intake", EggIntakeReportView.as_view(), name="report-egg-intake"),
    path("reports/incubation", IncubationReportView.as_view(), name="report-incubation"),
    path("reports/delivery-challan", DeliveryChallanReportView.as_view(), name="report-delivery-challan"),
    path("reports/chick-sale", ChickSaleReportView.as_view(), name="report-chick-sale"),
    path("reports/customer-list", CustomerListReportView.as_view(), name="report-customer-list"),
    path("reports/supplier-list", SupplierListReportView.as_view(), name="report-supplier-list"),
    path("reports/customer-receipt", CustomerReceiptReportView.as_view(), name="report-customer-receipt"),
    path("reports/farmer-ledger", FarmerLedgerReportView.as_view(), name="report-farmer-ledger"),
    path("reports/farmer-reconciliation", FarmerReconciliationReportView.as_view(),
         name="report-farmer-reconciliation"),
    path("reports/transfer-charges", TransferChargesReportView.as_view(), name="report-transfer-charges"),
    path("reports/petty-expense", PettyExpenseReportView.as_view(), name="report-petty-expense"),
    path("reports/petty-cash", PettyCashStatementReportView.as_view(), name="report-petty-cash"),
    path("broiler/bird-sale-filters", BirdSaleFiltersView.as_view(), name="bird-sale-filters"),
    path("broiler/lifting-filters", LiftingFiltersView.as_view(), name="lifting-filters"),
    *[path(f"hatchery/{register}/<int:pk>/attachments", view.as_view(),
           name=f"hatchery-{register}-files")
      for register, view in HATCHERY_FILE_VIEWS.items()],
    *[path(f"purchase/{register}/<int:pk>/attachments", view.as_view(),
           name=f"purchase-{register}-files")
      for register, view in PURCHASE_FILE_VIEWS.items()],
    *[path(f"inventory/{register}/<int:pk>/attachments", view.as_view(),
           name=f"inventory-{register}-files")
      for register, view in INVENTORY_FILE_VIEWS.items()],
    path("purchase/general-purchase-filters", GeneralPurchaseFiltersView.as_view(),
         name="general-purchase-filters"),
    path("broiler/gc-settlement-filters", GCSettlementFiltersView.as_view(),
         name="gc-settlement-filters"),
    path("broiler/gc-settlements/<int:pk>/attachments", GCSettlementFilesView.as_view(),
         name="gc-settlement-files"),
    path("broiler/gc-payment-filters", GCPaymentFiltersView.as_view(), name="gc-payment-filters"),
    path("broiler/gc-payments/<int:pk>/attachments", GCPaymentFilesView.as_view(),
         name="gc-payment-files"),
    path("broiler/chicks-placement-filters", ChicksPlacementFiltersView.as_view(),
         name="chicks-placement-filters"),
    path("broiler/chicks-placement/<int:pk>/attachments", ChicksPlacementFilesView.as_view(),
         name="chicks-placement-files"),
    path("broiler/daily-entry-filters", DailyEntryFiltersView.as_view(), name="daily-entry-filters"),
    path("broiler/daily-entry-diseases", DailyEntryDiseasesView.as_view(), name="daily-entry-diseases"),
    path("broiler/daily-entries/<int:pk>/attachments", DailyEntryFilesView.as_view(),
         name="daily-entry-files"),
    path("broiler/medicine-entry-filters", MedicineEntryFiltersView.as_view(),
         name="medicine-entry-filters"),
    path("broiler/medicine-vaccine-entries/<int:pk>/attachments", MedicineEntryFilesView.as_view(),
         name="medicine-entry-files"),
    path("broiler/location-capture-filters", FarmCaptureFiltersView.as_view(),
         name="location-capture-filters"),
    path("broiler/setup-request-filters", SetupRequestFiltersView.as_view(),
         name="setup-request-filters"),
    path("broiler/farmer-farm-setup-requests/<int:pk>/attachments", SetupRequestFilesView.as_view(),
         name="setup-request-files"),
    path("broiler/bird-receipt-filters", BirdReceiptFiltersView.as_view(), name="bird-receipt-filters"),
    path("broiler/bird-sale-receipts/<int:pk>/attachments", BirdReceiptFilesView.as_view(),
         name="bird-receipt-files"),
    # The last part names the document as the web's send does.
    path("whatsapp/document/sales/<int:doc_id>", ChickSaleWhatsappView.as_view(),
         name="whatsapp-document-sales"),
    path("whatsapp/document/chick_receipt/<int:doc_id>", ChickReceiptWhatsappView.as_view(),
         name="whatsapp-document-chick-receipt"),
    path("whatsapp/document/dispatch/<int:doc_id>", DeliveryChallanWhatsappView.as_view(),
         name="whatsapp-document-dispatch"),
    path("whatsapp/document/bird_receipt/<int:doc_id>", BirdReceiptWhatsappView.as_view(),
         name="whatsapp-document-bird-receipt"),
    path("whatsapp/document/bird_sale/<int:doc_id>", BirdSaleWhatsappView.as_view(),
         name="whatsapp-bird-sale"),
    path("reports/team-attendance", TeamAttendanceReportView.as_view(), name="report-team-attendance"),
    path("reports/daily-attendance", DailyAttendanceReportView.as_view(), name="report-daily-attendance"),
    path("reports/attendance-register", AttendanceRegisterReportView.as_view(), name="report-attendance-register"),
    path("reports/leave-register", LeaveRegisterReportView.as_view(), name="report-leave-register"),
    path("reports/payroll-register", PayrollRegisterReportView.as_view(), name="report-payroll-register"),
    path("reports/employee-master", EmployeeMasterReportView.as_view(), name="report-employee-master"),
    # SMS actions (not plain CRUD) — declared before the router so they win.
    path("sms/templates/<int:pk>/send", SmsTemplateSendView.as_view(), name="sms-template-send"),
    path("sms/messages/<int:pk>/retry", SmsMessageRetryView.as_view(), name="sms-message-retry"),
    # SMS Transaction: browse SMS-eligible documents across every registered
    # source and send to the selected ones — the phone's version of the web
    # SMS Transaction page.
    path("sms/doc-sources", SmsDocSourcesView.as_view(), name="sms-doc-sources"),
    path("sms/parties", SmsPartiesView.as_view(), name="sms-parties"),
    path("sms/transaction/documents", SmsTransactionDocumentsView.as_view(),
         name="sms-transaction-documents"),
    path("sms/transaction/preview", SmsTransactionPreviewView.as_view(),
         name="sms-transaction-preview"),
    path("sms/transaction/send", SmsTransactionSendView.as_view(), name="sms-transaction-send"),
    path("sms/transaction/options", SmsTransactionOptionsView.as_view(),
         name="sms-transaction-options"),
    path("sms/history", SmsHistoryView.as_view(), name="sms-history"),
    path("sms/settings-page", SmsSettingsPhoneView.as_view(), name="sms-settings-page"),
    path("sms/settings-page/test", SmsSettingsTestView.as_view(), name="sms-settings-test"),
    path("sms/template-options", SmsTemplateOptionsView.as_view(), name="sms-template-options"),
    # WhatsApp: Transaction Messaging, History and the template form.
    path("whatsapp/transaction/options", WhatsappTransactionOptionsView.as_view(),
         name="whatsapp-transaction-options"),
    path("whatsapp/transaction/documents", WhatsappTransactionDocumentsView.as_view(),
         name="whatsapp-transaction-documents"),
    path("whatsapp/transaction/send", WhatsappTransactionSendView.as_view(),
         name="whatsapp-transaction-send"),
    path("whatsapp/contact-check", WhatsappContactCheckView.as_view(),
         name="whatsapp-contact-check"),
    path("whatsapp/history", WhatsappHistoryView.as_view(), name="whatsapp-history"),
    path("whatsapp/history/refresh-status", WhatsappHistoryRefreshAllView.as_view(),
         name="whatsapp-history-refresh-all"),
    path("whatsapp/history/<int:pk>/refresh-status", WhatsappHistoryRefreshView.as_view(),
         name="whatsapp-history-refresh"),
    path("whatsapp/history/<int:pk>/retry", WhatsappHistoryRetryView.as_view(),
         name="whatsapp-history-retry"),
    path("whatsapp/template-options", WhatsappTemplateOptionsView.as_view(),
         name="whatsapp-template-options"),
    path("whatsapp/templates/<int:pk>/send", WhatsappTemplateSendView.as_view(),
         name="whatsapp-template-send"),
    path("whatsapp/settings-page", WhatsappSettingsPhoneView.as_view(),
         name="whatsapp-settings-page"),
    path("whatsapp/settings-page/test", WhatsappSettingsTestView.as_view(),
         name="whatsapp-settings-test"),
    path("whatsapp/conversations/contacts", WhatsappContactsView.as_view(),
         name="whatsapp-contacts"),
    path("whatsapp/conversations/thread", WhatsappThreadView.as_view(),
         name="whatsapp-thread"),
    path("whatsapp/conversations/media", WhatsappMediaLinkView.as_view(),
         name="whatsapp-media"),
    path("whatsapp/conversations/reply", WhatsappReplyView.as_view(),
         name="whatsapp-reply"),
    path("whatsapp/conversations/sync-contact", WhatsappSyncContactView.as_view(),
         name="whatsapp-sync-contact"),
    # Push notifications: device registration + a user-triggered test.
    path("devices/register", DeviceRegisterView.as_view(), name="device-register"),
    path("devices/test", DeviceTestView.as_view(), name="device-test"),
    path("hatchery/change-requests/<int:pk>/<str:decision>",
         ChangeRequestReviewView.as_view(), name="change-request-review"),
    path("hatchery/change-requests/create",
         ChangeRequestCreateView.as_view(), name="change-request-create"),
    # Admin-defined drop-down choices for the fields the web binds to a pick list.
    path("picklists/field-config", PicklistFieldConfigView.as_view(), name="picklist-field-config"),
    # Access management (admin): role module toggles + user role assignment.
    path("user/users/create", UserCreateView.as_view(), name="user-create"),
    path("user/access/roles", RolesAccessView.as_view(), name="access-roles"),
    path("user/roles/<int:pk>/module", RoleModuleView.as_view(), name="role-module"),
    path("user/roles/<int:pk>/mobile-module", RoleMobileModuleView.as_view(),
         name="role-mobile-module"),
    path("user/roles/<int:pk>", RoleView.as_view(), name="role-detail"),
    path("user/users/<int:pk>/roles", UserRolesView.as_view(), name="user-roles"),
    # Inventory + Purchase transaction writes — reuse the web posting logic
    # (declared before the router so they win over the read-only resource routes).
    *account_write_urls(),
    *broiler_write_urls(),
    # The supervisor's own round: today's route and the check-in and
    # check-out at each farm on it.
    *broiler_route_urls(),
    *broiler_planner_urls(),
    *broiler_finder_urls(),
    *broiler_route_screen_urls(),
    *hatchery_write_urls(),
    *hr_write_urls(),
    path("tracking/app-status", AppTrackingStatusView.as_view(), name="tracking-app-status"),
    path("tracking/app-points", AppTrackingPointsView.as_view(), name="tracking-app-points"),
    # Layer: server-described screens (see layer/api.py) - the phone app draws what it is told.
    *layer_urls(),
    *inventory_write_urls(),
    *purchase_write_urls(),
    *sales_write_urls(),
    path("", include(router.urls)),
]
