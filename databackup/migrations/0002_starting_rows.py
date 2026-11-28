"""The single settings and pause rows, and an active "Backup Failed" alert rule: a backup that fails in
silence is worse than none, so this one alert does not wait to be switched on. It reaches superusers only."""
from django.db import migrations

RULE = "Backup Failed — default"


def create(apps, schema_editor):
    apps.get_model("databackup", "BackupSettings").objects.get_or_create(pk=1)
    apps.get_model("databackup", "PauseState").objects.get_or_create(pk=1)
    rules = apps.get_model("alerthub", "AlertRule").objects
    if not rules.filter(rule_key="system.backup_failed").exists():
        rules.create(name=RULE, rule_key="system.backup_failed", priority="critical", operator="gte",
                     is_active=True)


def remove(apps, schema_editor):
    apps.get_model("alerthub", "AlertRule").objects.filter(name=RULE, rule_key="system.backup_failed").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("databackup", "0001_initial"),
        ("alerthub", "0011_alter_alertrule_rule_key"),
    ]
    operations = [migrations.RunPython(create, remove)]
