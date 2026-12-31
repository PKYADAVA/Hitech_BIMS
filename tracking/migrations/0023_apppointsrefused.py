from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('hr', '0036_salarycomponent_payrollperiod_and_more'),
        ('tracking', '0022_app_auto_sync'),
    ]

    operations = [
        migrations.CreateModel(
            name='AppPointsRefused',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('date', models.DateField(help_text='The day the refused points were recorded on the phone.')),
                ('accuracy', models.PositiveIntegerField(default=0, help_text='Too weak a GPS fix.')),
                ('outside_shift', models.PositiveIntegerField(default=0)),
                ('mock', models.PositiveIntegerField(default=0)),
                ('invalid', models.PositiveIntegerField(default=0)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('employee', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='app_points_refused', to='hr.employee')),
            ],
            options={
                'verbose_name': 'App Points Refused',
                'db_table': 'employee_app_points_refused',
            },
        ),
        migrations.AddConstraint(
            model_name='apppointsrefused',
            constraint=models.UniqueConstraint(fields=('employee', 'date'), name='uq_points_refused_employee_date'),
        ),
    ]
