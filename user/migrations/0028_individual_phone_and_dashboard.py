from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('user', '0027_phone_mark_attendance_edit'),
    ]

    operations = [
        migrations.AddField(
            model_name='userprofile', name='individual_mobile',
            field=models.BooleanField(default=False)),
        migrations.AddField(
            model_name='userprofile', name='individual_dashboard',
            field=models.BooleanField(default=False)),
        migrations.CreateModel(
            name='UserMobileAccess',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('module_key', models.CharField(max_length=50)),
                ('enabled', models.BooleanField(default=True)),
                ('position', models.PositiveIntegerField(default=0)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mobile_modules', to=settings.AUTH_USER_MODEL)),
            ],
            options={'verbose_name': 'User mobile module access', 'verbose_name_plural': 'User mobile module access',
                     'ordering': ['position', 'module_key'], 'unique_together': {('user', 'module_key')}},
        ),
        migrations.CreateModel(
            name='UserMobileTabPermission',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('tab_code', models.CharField(max_length=100)),
                ('can_view', models.BooleanField(default=False)),
                ('can_add', models.BooleanField(default=False)),
                ('can_edit', models.BooleanField(default=False)),
                ('can_delete', models.BooleanField(default=False)),
                ('can_upload', models.BooleanField(blank=True, default=None, null=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='mobile_tab_permissions', to=settings.AUTH_USER_MODEL)),
            ],
            options={'verbose_name': 'User mobile screen permission', 'verbose_name_plural': 'User mobile screen permissions',
                     'ordering': ['tab_code'], 'unique_together': {('user', 'tab_code')}},
        ),
        migrations.CreateModel(
            name='UserDashboardWidget',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('widget_key', models.CharField(max_length=50)),
                ('enabled', models.BooleanField(default=True)),
                ('position', models.PositiveIntegerField(default=0)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='dashboard_widgets', to=settings.AUTH_USER_MODEL)),
            ],
            options={'verbose_name': 'User dashboard widget access', 'verbose_name_plural': 'User dashboard widget access',
                     'ordering': ['position', 'widget_key'], 'unique_together': {('user', 'widget_key')}},
        ),
    ]
