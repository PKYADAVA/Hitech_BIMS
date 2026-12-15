from django.db import migrations, models


def carry_over(apps, schema_editor):
    """"Required" stays required; "Optional" is the new field's default."""
    settings_model = apps.get_model("tracking", "TrackingSettings")
    settings_model.objects.filter(selfie_required_for_attendance=True).update(selfie_mode="mandatory")


class Migration(migrations.Migration):

    dependencies = [("tracking", "0011_employeeattendancebreak")]

    operations = [
        migrations.AddField(
            model_name="trackingsettings",
            name="selfie_mode",
            field=models.CharField(
                choices=[("off", "Off - no selfie"), ("optional", "Optional - can be skipped"),
                         ("mandatory", "Mandatory")],
                default="optional", max_length=10,
                help_text="The selfie on self-service check in/out: not taken at all, asked "
                          "for but skippable, or required.",
            ),
        ),
        migrations.AlterField(
            model_name="trackingsettings",
            name="selfie_required_for_attendance",
            field=models.BooleanField(
                default=False, editable=False,
                help_text="Kept in step with selfie_mode on save, for older code.",
            ),
        ),
        migrations.RunPython(carry_over, migrations.RunPython.noop),
    ]
