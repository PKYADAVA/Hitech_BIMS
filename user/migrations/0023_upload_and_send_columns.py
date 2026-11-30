"""The Upload, WhatsApp and SMS columns.

All unset to begin with, which means "as before": Upload follows Add or Edit,
and a register's Send tick follows Add on that channel's Transaction Send.
"""
from django.db import migrations, models

COLUMNS = ("can_upload", "can_whatsapp", "can_sms")


class Migration(migrations.Migration):

    dependencies = [
        ("user", "0022_save_update_follow_add_edit"),
    ]

    operations = [
        migrations.AddField(
            model, column, models.BooleanField(blank=True, default=None, null=True))
        for model in ("grouptabpermission", "usertabpermission")
        for column in COLUMNS
    ]
