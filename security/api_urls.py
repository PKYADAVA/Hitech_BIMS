from django.urls import path

from . import api

ACTIONS = {"approve": "devices.approve", "reject": "devices.approve", "block": "devices.block",
           "trust": "devices.trust", "revoke": "devices.revoke"}

urlpatterns = [
    path("me", api.MeView.as_view(), name="me"),
    path("summary", api.SummaryView.as_view(), name="summary"),
    path("mine", api.MineView.as_view(), name="mine"),
    path("devices", api.DeviceListView.as_view(), name="devices"),
    path("devices/export", api.DeviceExportView.as_view(), name="device-export"),
    path("devices/register", api.OwnDeviceReportView.as_view(), name="device-register"),
    path("devices/<int:pk>", api.DeviceDetailView.as_view(), name="device-detail"),
    *[path(f"devices/{name}", api.DeviceActionView.as_view(action=name, permission=code),
           name=f"device-{name}")
      for name, code in ACTIONS.items()],
    path("sessions", api.SessionListView.as_view(), name="sessions"),
    path("sessions/export", api.SessionExportView.as_view(), name="session-export"),
    path("sessions/revoke", api.SessionRevokeView.as_view(), name="session-revoke"),
    path("sessions/punch-out", api.SessionPunchOutView.as_view(), name="session-punch-out"),
    path("sessions/revoke-all", api.SessionRevokeAllView.as_view(), name="session-revoke-all"),
    path("signin-rules", api.RuleListView.as_view(), name="rules"),
    path("signin-rules/<int:user_id>", api.RuleDetailView.as_view(), name="rule"),
    path("policies", api.PolicyView.as_view(), name="policies"),
    path("policies/reset", api.PolicyResetView.as_view(), name="policy-reset"),
    path("role-permissions", api.RolePermissionView.as_view(), name="role-permissions"),
    path("login-history", api.LoginHistoryView.as_view(), name="login-history"),
    path("login-history/export", api.LoginHistoryExportView.as_view(), name="login-history-export"),
    path("audit-logs", api.AuditLogView.as_view(), name="audit-logs"),
    path("audit-logs/export", api.AuditExportView.as_view(), name="audit-log-export"),
]
