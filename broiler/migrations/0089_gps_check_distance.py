from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('broiler', '0088_gps_channels'),
    ]

    operations = [
        migrations.AddField(
            model_name='dailyentrygeofencesettings',
            name='check_distance',
            field=models.BooleanField(
                default=True,
                help_text='When on, the entry has to be made within the allowed distance of the farm. When off, only the farm\'s own position has to be on file: the person\'s position is not asked for, checked or flagged.'),
        ),
        migrations.AddField(
            model_name='dailyentrygeofenceuserrule',
            name='check_distance',
            field=models.CharField(
                blank=True, default='', max_length=3,
                choices=[('', 'Company default'), ('yes', 'Check'), ('no', 'Do not check')]),
        ),
    ]
