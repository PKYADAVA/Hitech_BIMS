from django.db import migrations, models


class Migration(migrations.Migration):
    """Additive: one nullable column. Existing rows and old code are unaffected."""

    dependencies = [
        ('api', '0004_idempotencyrecord_location'),
    ]

    operations = [
        migrations.AddField(
            model_name='idempotencyrecord',
            name='evidence',
            field=models.JSONField(blank=True, null=True),
        ),
    ]
