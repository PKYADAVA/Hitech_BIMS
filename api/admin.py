from django.contrib import admin

from .models import MobileEvent


@admin.register(MobileEvent)
class MobileEventAdmin(admin.ModelAdmin):
    """The administrator's view of what is going wrong on phones.

    Read-only: these are reports from devices, not records anyone edits. Filter
    by type, app version or Android version to see whether a fault belongs to
    one build or one kind of handset.
    """

    list_display = ("received_at", "event_type", "message", "count", "user",
                    "app_version", "os_version", "device_model")
    list_filter = ("event_type", "app_version", "os_version", "device_model")
    search_fields = ("message", "device_id", "user__username")
    date_hierarchy = "received_at"
    readonly_fields = [f.name for f in MobileEvent._meta.fields]
    ordering = ("-received_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
