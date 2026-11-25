"""Give Layer its own branch master.

0001 pointed ``LayerFarm.branch`` at ``broiler.Branch``. Layer is a separate
module, so it gets ``LayerBranch`` and the farm moves to it. Existing farms are
carried across: each distinct broiler branch a farm used becomes one
LayerBranch of the same name, and the farm is re-pointed at it, so no farm is
orphaned and nothing is lost.

Reversible. Going back re-points each farm at the broiler branch of the same
name; a farm whose branch has no namesake there cannot be restored and stops the
reverse with a clear message rather than guessing.
"""
import django.core.validators
import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def farms_to_layer_branches(apps, schema_editor):
    LayerFarm = apps.get_model("layer", "LayerFarm")
    LayerBranch = apps.get_model("layer", "LayerBranch")
    made = {}
    n = LayerBranch.objects.count()
    for farm in LayerFarm.objects.select_related("old_branch").order_by("id"):
        key = farm.old_branch_id
        if key not in made:
            old = farm.old_branch
            existing = LayerBranch.objects.filter(name=old.branch_name).first()
            if existing is None:
                n += 1
                existing = LayerBranch.objects.create(
                    code=f"LBR-{n:04d}", name=old.branch_name, latitude=old.latitude,
                    longitude=old.longitude, is_active=old.is_active)
            made[key] = existing
        farm.layer_branch = made[key]
        farm.save(update_fields=["layer_branch"])


def layer_branches_to_farms(apps, schema_editor):
    LayerFarm = apps.get_model("layer", "LayerFarm")
    Branch = apps.get_model("broiler", "Branch")
    for farm in LayerFarm.objects.select_related("layer_branch").order_by("id"):
        target = Branch.objects.filter(branch_name=farm.layer_branch.name).first()
        if target is None:
            raise RuntimeError(
                f"Cannot reverse: farm '{farm.name}' is under Layer branch '{farm.layer_branch.name}', "
                "which has no broiler branch of the same name to go back to.")
        farm.old_branch = target
        farm.save(update_fields=["old_branch"])


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("hr", "0036_salarycomponent_payrollperiod_and_more"),
        ("broiler", "0084_medicinevaccineentryattachment_and_more"),
        ("layer", "0001_initial"),
    ]

    operations = [
        migrations.CreateModel(
            name="LayerBranch",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("code", models.CharField(blank=True, editable=False, max_length=20, unique=True)),
                ("name", models.CharField(max_length=120, unique=True)),
                ("address", models.TextField(blank=True)),
                ("latitude", models.FloatField(blank=True, null=True, validators=[
                    django.core.validators.MinValueValidator(-90), django.core.validators.MaxValueValidator(90)])),
                ("longitude", models.FloatField(blank=True, null=True, validators=[
                    django.core.validators.MinValueValidator(-180), django.core.validators.MaxValueValidator(180)])),
                ("is_active", models.BooleanField(default=True)),
                ("created_by", models.ForeignKey(blank=True, editable=False, null=True,
                                                 on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                                                 to=settings.AUTH_USER_MODEL)),
                ("manager", models.ForeignKey(blank=True, help_text="Branch manager (an existing employee).",
                                              null=True, on_delete=django.db.models.deletion.SET_NULL,
                                              related_name="+", to="hr.employee")),
                ("modified_by", models.ForeignKey(blank=True, editable=False, null=True,
                                                  on_delete=django.db.models.deletion.SET_NULL, related_name="+",
                                                  to=settings.AUTH_USER_MODEL)),
            ],
            options={"verbose_name_plural": "layer branches", "ordering": ["name"]},
        ),
        migrations.CreateModel(
            name="LayerBranchAccess",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("branches", models.ManyToManyField(blank=True, related_name="+", to="layer.layerbranch")),
                ("group", models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,
                                               related_name="layer_branch_access", to="auth.group")),
            ],
        ),
        # Swap the farm's branch in steps that keep existing rows valid.
        migrations.AlterField(
            model_name="layerfarm", name="branch",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="layer_farms", to="broiler.branch"),
        ),
        migrations.RenameField(model_name="layerfarm", old_name="branch", new_name="old_branch"),
        migrations.AddField(
            model_name="layerfarm", name="layer_branch",
            field=models.ForeignKey(null=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name="farms", to="layer.layerbranch"),
        ),
        migrations.RunPython(farms_to_layer_branches, layer_branches_to_farms),
        migrations.RemoveField(model_name="layerfarm", name="old_branch"),
        migrations.RenameField(model_name="layerfarm", old_name="layer_branch", new_name="branch"),
        migrations.AlterField(
            model_name="layerfarm", name="branch",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,
                                    related_name="farms", to="layer.layerbranch"),
        ),
    ]
