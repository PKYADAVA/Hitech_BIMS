from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0036_salarycomponent_payrollperiod_and_more'),
        ('tracking', '0021_web_punch_out'),
    ]

    operations = [
        migrations.AddField(
            model_name='apptrackingsettings',
            name='auto_sync_employees',
            field=models.ManyToManyField(blank=True, help_text='Pilot: recorded employees whose phone also sends waiting points by itself when the network comes back.', related_name='+', to='hr.employee'),
        ),
    ]
