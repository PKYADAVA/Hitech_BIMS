from django.urls import path

from databackup import views

urlpatterns = [
    path("data-backup/", views.page, name="data_backup"),
    path("data-backup/start/", views.start, name="data_backup_start"),
    path("data-backup/cancel/", views.cancel, name="data_backup_cancel"),
    path("data-backup/resume/", views.resume, name="data_backup_resume"),
    path("data-backup/settings/", views.save_settings, name="data_backup_settings"),
    path("data-backup/download/<int:pk>/", views.download, name="data_backup_download"),
    path("data-backup/status/", views.status, name="data_backup_status"),
    path("data-backup/restore-test/<int:pk>/", views.restore_test, name="data_backup_restore_test"),
    path("data-backup/restore-test/cancel/", views.cancel_restore_test, name="data_backup_restore_cancel"),
    path("data-backup/restore-test/status/", views.restore_status, name="data_backup_restore_status"),
]
