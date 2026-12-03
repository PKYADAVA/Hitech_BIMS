"""Save and Update become real rights.

Both columns were stored and never read, so what is in them says nothing about
what anyone meant. They are cleared to "unset", which follows Add and Edit: no
role loses the ability to save because of this migration.
"""
from django.db import migrations, models


def unset(apps, schema_editor):
    for name in ("GroupTabPermission", "UserTabPermission"):
        apps.get_model("user", name).objects.update(can_save=None, can_update=None)


def settle(apps, schema_editor):
    """Going back: the columns cannot hold "unset" any more."""
    for name in ("GroupTabPermission", "UserTabPermission"):
        rows = apps.get_model("user", name).objects
        rows.filter(can_save__isnull=True).update(can_save=False)
        rows.filter(can_update__isnull=True).update(can_update=False)


def _field():
    return models.BooleanField(blank=True, default=None, null=True)


class Migration(migrations.Migration):

    dependencies = [
        ("user", "0021_impersonationsettings_allow_writes"),
    ]

    operations = [
        migrations.AlterField("grouptabpermission", "can_save", _field()),
        migrations.AlterField("grouptabpermission", "can_update", _field()),
        migrations.AlterField("usertabpermission", "can_save", _field()),
        migrations.AlterField("usertabpermission", "can_update", _field()),
        migrations.RunPython(unset, settle),
    ]
