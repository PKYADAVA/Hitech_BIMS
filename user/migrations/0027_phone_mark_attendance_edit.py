"""Mark Attendance becomes a screen of the phone app, so Mobile Access now decides who may save it.

Until now the app opened the web page, where Web Access Edit decided, and the Mobile Access row had
only a View box.  Each group that was set up with that row is given the phone Edit its members
already had on that page, so nobody gains or loses anything on the day this goes live.
"""
from django.db import migrations


def carry_edit(apps, schema_editor):
    TabPerm = apps.get_model("user", "GroupTabPermission")
    Profile = apps.get_model("user", "GroupAccessProfile")
    Screens = apps.get_model("user", "GroupMobileTabPermission")

    for row in Screens.objects.filter(tab_code="mark_attendance", can_view=True):
        web_rows = TabPerm.objects.filter(group_id=row.group_id)
        # A group the web has never been set up for is left open there.
        if not web_rows.exists() and not Profile.objects.filter(group_id=row.group_id).exists():
            edit = True
        else:
            web = web_rows.filter(tab_code="mark_attendance").first()
            edit = bool(web and web.can_edit and web.can_update is not False)
        if row.can_edit != edit:
            row.can_edit = edit
            row.save(update_fields=["can_edit"])


class Migration(migrations.Migration):

    dependencies = [
        ("user", "0026_phone_access_independent"),
    ]

    operations = [
        migrations.RunPython(carry_edit, migrations.RunPython.noop),
    ]
