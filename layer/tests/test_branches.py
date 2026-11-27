"""The Layer branch master, branch-level data access, and the migration that
moved farms off the broiler branch."""
from django.contrib.auth.models import Group
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase
from django.urls import reverse

from layer.models import LayerBranch, LayerBranchAccess
from layer.scoping import allowed_branch_ids
from layer.tests.factories import (make_branch, make_placement, make_receipt, make_world,
                                   plain_user, post, superuser)
from user.models import GroupTabPermission


class BranchScopingTests(TestCase):
    """Layer users are limited by Layer branch (LayerBranchAccess)."""

    def setUp(self):
        self.group = Group.objects.create(name="Akbarpur only")
        self.mine, self.theirs = make_branch("Akbarpur"), make_branch("Basti")
        LayerBranchAccess.objects.create(group=self.group).branches.add(self.mine)
        for tab in ("layer_branch_list", "layer_farm_list", "layer_flock_list",
                    "layer_chick_receipt_list", "layer_population_report"):
            GroupTabPermission.objects.create(group=self.group, tab_code=tab, can_view=True,
                                              can_add=True, can_edit=True, can_print=True)
        self.user = plain_user("scoped", [self.group])
        self.client.force_login(self.user)
        self.mine_w = make_world(branch=self.mine)
        self.their_w = make_world(branch=self.theirs)

    def test_branch_list_shows_only_the_users_branches(self):
        got = {r["obj"].pk for r in self.client.get(reverse("layer_branch_list")).context["rows"]}
        self.assertEqual(got, {self.mine.pk})

    def test_lists_show_only_farms_in_scope(self):
        farms = {farm.pk for farm in self.client.get(reverse("layer_farm_list")).context["rows"]}
        self.assertEqual(farms, {self.mine_w["farm"].pk})

    def test_out_of_scope_records_are_not_found(self):
        flock = reverse("layer_flock_detail", args=[self.their_w["flock"].pk])
        mine = reverse("layer_flock_detail", args=[self.mine_w["flock"].pk])
        self.assertEqual(self.client.get(flock).status_code, 404)
        self.assertEqual(self.client.get(mine).status_code, 200)
        self.assertEqual(self.client.get(reverse("layer_branch_edit", args=[self.theirs.pk])).status_code, 404)

    def test_out_of_scope_branch_and_farm_cannot_be_chosen_on_forms(self):
        farm_form = self.client.get(reverse("layer_farm_add")).context["form"]
        self.assertEqual(list(farm_form.fields["branch"].queryset), [self.mine])
        flock_form = self.client.get(reverse("layer_flock_add")).context["form"]
        self.assertEqual(list(flock_form.fields["farm"].queryset), [self.mine_w["farm"]])

    def test_documents_of_other_branches_are_hidden(self):
        theirs = post(make_receipt(self.their_w), superuser())
        resp = self.client.get(reverse("layer_chick_receipt_detail", args=[theirs.pk]))
        self.assertEqual(resp.status_code, 404)

    def test_population_report_excludes_other_branches(self):
        admin = superuser()
        for w in (self.mine_w, self.their_w):
            r = post(make_receipt(w), admin)
            post(make_placement(w, r, w["shed_a"], 500), admin)
        rows = self.client.get(reverse("layer_population_report")).context["rows"]
        self.assertEqual([r[4] for r in rows if r[3] == "Total"], [500])

    def test_a_group_with_no_access_row_is_unrestricted(self):
        other = plain_user("free", [Group.objects.create(name="Unconfigured")])
        self.assertIsNone(allowed_branch_ids(other))
        self.assertEqual(allowed_branch_ids(self.user), {self.mine.pk})

    def test_a_row_with_no_branches_permits_nothing(self):
        empty = Group.objects.create(name="Nothing")
        LayerBranchAccess.objects.create(group=empty)
        self.assertEqual(allowed_branch_ids(plain_user("none", [empty])), set())

    def test_groups_combine_as_a_union(self):
        second = Group.objects.create(name="Basti only")
        LayerBranchAccess.objects.create(group=second).branches.add(self.theirs)
        both = plain_user("both", [self.group, second])
        self.assertEqual(allowed_branch_ids(both), {self.mine.pk, self.theirs.pk})

    def test_admin_is_never_restricted(self):
        self.assertIsNone(allowed_branch_ids(superuser("root2")))


class BranchMasterTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.client.force_login(self.admin)

    def test_branch_is_created_with_an_auto_code_and_audit_stamp(self):
        resp = self.client.post(reverse("layer_branch_add"), {
            "name": "Gorakhpur Layer Branch", "address": "Gorakhpur", "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        b = LayerBranch.objects.get(name="Gorakhpur Layer Branch")
        self.assertTrue(b.code.startswith("LBR-"))
        self.assertEqual(b.created_by, self.admin)

    def test_branch_names_are_unique(self):
        make_branch("Dup")
        resp = self.client.post(reverse("layer_branch_add"), {"name": "Dup"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(LayerBranch.objects.filter(name="Dup").count(), 1)

    def test_a_branch_with_farms_cannot_be_deleted(self):
        w = make_world()
        self.client.post(reverse("layer_branch_delete", args=[w["branch"].pk]))
        self.assertTrue(LayerBranch.objects.filter(pk=w["branch"].pk).exists())

    def test_an_empty_branch_can_be_deactivated_and_deleted(self):
        b = make_branch("Empty")
        self.client.post(reverse("layer_branch_toggle_active", args=[b.pk]))
        b.refresh_from_db()
        self.assertFalse(b.is_active)
        self.client.post(reverse("layer_branch_delete", args=[b.pk]))
        self.assertFalse(LayerBranch.objects.filter(pk=b.pk).exists())

    def test_inactive_branch_is_not_offered_for_a_new_farm(self):
        live, dead = make_branch("Live"), make_branch("Dead")
        dead.is_active = False
        dead.save()
        offered = set(self.client.get(reverse("layer_farm_add")).context["form"].fields["branch"].queryset)
        self.assertIn(live, offered)
        self.assertNotIn(dead, offered)

    def test_settings_page_grants_and_clears_branch_access(self):
        b1 = make_branch("One")
        g = Group.objects.create(name="Clerks")
        save = reverse("layer_workflow_settings_save")
        body = {"section": "access", "group": g.pk, "org": "1"}
        self.client.post(save, {**body, "units_mode": "some", "units": [b1.pk]})
        self.assertEqual(set(g.layer_branch_access.branches.all()), {b1})
        self.client.post(save, {**body, "units_mode": "all"})         # all units: unrestricted again
        self.assertFalse(LayerBranchAccess.objects.filter(group=g).exists())
        self.client.post(save, {**body, "units_mode": "some"})        # restricted, to nothing
        self.assertEqual(g.layer_branch_access.branches.count(), 0)

    def test_settings_page_lists_branches_for_each_group(self):
        make_branch("Listed")
        Group.objects.create(name="Clerks")
        html = self.client.get(reverse("layer_workflow_settings")).content.decode()
        self.assertIn("Listed", html)
        self.assertIn("Selected units", html)


class FarmsMovedOffBroilerBranchMigrationTests(TransactionTestCase):
    """0002 re-points existing farms at new Layer branches without losing any."""

    migrate_from = [("layer", "0001_initial")]
    migrate_to = [("layer", "0002_layer_branch")]

    def _migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        # leave the schema fully migrated for whatever test runs next
        MigrationExecutor(connection).migrate(MigrationExecutor(connection).loader.graph.leaf_nodes())

    def test_farms_keep_their_branch_by_name_and_share_one_layer_branch(self):
        old = self._migrate(self.migrate_from)
        Region, Branch = old.get_model("broiler", "Region"), old.get_model("broiler", "Branch")
        Farm = old.get_model("layer", "LayerFarm")
        region = Region.objects.create(description="East")
        akb = Branch.objects.create(code="B-1", branch_name="AKBARPUR BRANCH", region=region, prefix="AKB", latitude=26.4)
        bas = Branch.objects.create(code="B-2", branch_name="BASTI BRANCH", region=region, prefix="BAS")
        f1 = Farm.objects.create(name="Farm 1", code="LF-0001", branch=akb)
        f2 = Farm.objects.create(name="Farm 2", code="LF-0002", branch=akb)
        f3 = Farm.objects.create(name="Farm 3", code="LF-0003", branch=bas)

        new = self._migrate(self.migrate_to)
        Farm, LBranch = new.get_model("layer", "LayerFarm"), new.get_model("layer", "LayerBranch")
        self.assertEqual(LBranch.objects.count(), 2)
        self.assertEqual(sorted(LBranch.objects.values_list("name", flat=True)),
                         ["AKBARPUR BRANCH", "BASTI BRANCH"])
        self.assertEqual(Farm.objects.get(pk=f1.pk).branch_id, Farm.objects.get(pk=f2.pk).branch_id)
        self.assertNotEqual(Farm.objects.get(pk=f1.pk).branch_id, Farm.objects.get(pk=f3.pk).branch_id)
        self.assertEqual(Farm.objects.get(pk=f3.pk).branch.name, "BASTI BRANCH")
        self.assertEqual(Farm.objects.count(), 3)
        self.assertTrue(all(b.code.startswith("LBR-") for b in LBranch.objects.all()))

    def test_migrating_with_no_farms_is_clean_and_reversible(self):
        self._migrate(self.migrate_to)
        old = self._migrate(self.migrate_from)
        self.assertEqual(old.get_model("layer", "LayerFarm").objects.count(), 0)
