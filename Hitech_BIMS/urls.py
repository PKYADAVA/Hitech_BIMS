"""
URL configuration for Hitech_BIMS project.
"""

from security.api_urls import urlpatterns as api_urls
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static

from .admin_import_template import admin_import_template
from .app_download import app_download
from .duplicate_check import duplicate_check
from api.tasks import purge_idempotency, reconcile_feed_ledger_task

# Define URL patterns
urlpatterns = [
    # Sample-template download for every import-export admin Import page.
    # Must precede the admin catch-all so it resolves under /admin/.
    path("admin/import-template/", admin_import_template, name="admin_import_template"),
    path("admin/", admin.site.urls),
    # Public: the address staff are given to install the Android app.
    path("app/", app_download, name="app_download"),
    # Routine cleanup an outside clock calls, beside /tasks/alert-scan/ and
    # guarded by the same token. See api/tasks.py.
    path("tasks/purge-idempotency/", purge_idempotency, name="purge_idempotency"),
    # Nightly check of the feed requirement ledger against the records. Detect
    # only; same token. See api/tasks.py.
    path("tasks/reconcile-feed-ledger/", reconcile_feed_ledger_task,
         name="reconcile_feed_ledger_task"),
    # Duplicate-entry alert the Add pages ask as a row is filled in.
    path("duplicate-check/<str:key>/", duplicate_check, name="duplicate_check"),
    path("", include("user.urls")),
    path("", include("broiler.urls")),
    path("", include("hatchery.urls")),
    path("", include("hatchery_master.urls")),
    path("", include("hr.urls")),
    path("", include("inventory.urls")),
    path("", include("account.urls")),
    path("", include("purchase.urls")),
    path("", include("sales.urls")),
    path("", include("notification.urls")),
    path("", include("environmental_monitoring.urls")),
    path("", include("tracking.urls")),
    # Layer Farming: a self-contained module (own masters, flocks, workflow).
    path("", include("layer.urls")),
    path("", include("picklist.urls")),
    # Data Backup (superusers) and the pause notice every page asks for.
    path("", include("databackup.urls")),
    # Alert & Audit module: /alerts/center/ page + /api/alerts/ REST API.
    path("", include("alerts.urls")),
    # Business Alerts & Notifications: /notifications/, /alert-config/ and the
    # /api/alerthub/ REST API that the bell, centre and dashboard widget read.
    path("", include("alerthub.urls")),
    # Mobile API v1 (JWT-authenticated; additive, does not affect the web app).
    # Security & Access: the website calls /api/security/, the app the same under /api/v1/.
    path("api/security/", include((api_urls, "security_api"), namespace="security_api")),
    path("api/v1/security/", include((api_urls, "security_api_v1"), namespace="security_api_v1")),
    path("", include("security.urls")),
    path("api/v1/", include("api.urls")),
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
