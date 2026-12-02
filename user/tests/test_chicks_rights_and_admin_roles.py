"""Chicks Placement's own boxes, and who may touch Admin roles.

A chicks placement is saved as a stock transfer. Its row of the matrix now
governs placements -- chick items moved to a farm -- and nothing else; holding
Stock Transfer still gives what it gave.

An Admin role skips the whole matrix, so only a superuser makes one, changes or
deletes one, gives it to anybody, or touches an account that holds one.
"""
import json
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from broiler.models import (Branch, BroilerBatch, BroilerFarm, Farmer, Region,
                            Supervisor)
from inventory.models import (Item, ItemCategory, ItemPriceList, StockReceive,
                              StockReceiveItem, StockTransfer, Warehouse)
from user.access import ALL_TAB_CODES
from user.models import GroupAccessProfile, GroupTabPermission

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
PASSWORD = "Zx9!qpLm27-probe"


class ChicksTestCase(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        supervisor = Supervisor.objects.create(branch=branch, name="R. Verma")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=supervisor, region=region, line="L1",
            farmer=Farmer.objects.create(farmer_name="S. Yadav"),
            farm_name="Running Farm", farm_capacity=5000)
        self.batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="OPEN-1",
            start_date=self.today - timedelta(days=5))
        self.store = Warehouse.objects.create(name="Main Store")
        self.chick = self.item("Day Old Chicks", "Broiler Chicks")
        self.feed = self.item("Starter Feed", "Feed")
        # A transfer is only accepted for an item with a price on its date.
        for priced in (self.chick, self.feed):
            ItemPriceList.objects.create(
                item=priced, price=35, effective_date=self.today - timedelta(days=30))
        # Stock in the store, so that a transfer out of it can really be saved.
        from account.models import ChartOfAccount

        received = StockReceive.objects.create(
            date=self.today - timedelta(days=10),
            chart_of_account=ChartOfAccount.objects.create(
                code="5001", description="Opening Stock", type="Expense"))
        for stocked in (self.chick, self.feed):
            StockReceiveItem.objects.create(
                receive=received, item=stocked, quantity=1000,
                location_type="warehouse", warehouse=self.store)
        StockTransfer.objects.bulk_create([
            StockTransfer(date=self.today, item=self.chick, quantity=100, trnum="PL-1",
                          from_warehouse=self.store, to_location_type="farm",
                          to_farm=self.farm, to_batch=self.batch),
            StockTransfer(date=self.today, item=self.feed, quantity=5, trnum="FD-1",
                          from_warehouse=self.store, to_location_type="farm",
                          to_farm=self.farm, to_batch=self.batch)])
        self.placement = StockTransfer.objects.get(trnum="PL-1")
        self.other = StockTransfer.objects.get(trnum="FD-1")

        self.group = Group.objects.create(name="Placement clerk")
        self.user = User.objects.create_user("placer", password="pw")
        self.user.groups.add(self.group)
        self.client.force_login(self.user)

    def item(self, description, category):
        return Item.objects.create(
            description=description,
            category=ItemCategory.objects.get_or_create(name=category)[0],
            valuation_method="Weighted Average", standard_cost_per_unit=40,
            usage="Consumed", source="Purchased", type="Raw Material",
            item_account="Expense")

    def grant(self, tab, **ticks):
        GroupTabPermission.objects.filter(group=self.group, tab_code=tab).delete()
        GroupTabPermission.objects.create(
            group=self.group, tab_code=tab,
            **{"can_%s" % action: on for action, on in ticks.items()})

    def row(self, item, to_type="farm"):
        return {"date": self.today.isoformat(), "item": item.id, "quantity": "10",
                "chicks_ordered": "10", "rate": "35",
                "from_location_type": "warehouse", "from_location_id": self.store.id,
                "to_location_type": to_type,
                "to_location_id": self.farm.id if to_type == "farm" else self.store.id,
                "to_batch": self.batch.id if to_type == "farm" else ""}

    def url(self, record=None):
        if record is None:
            return reverse("stock_transfer_api_list")
        return reverse("stock_transfer_api", args=[record.id])

    def send(self, method, url, data=None):
        return getattr(self.client, method)(
            url, json.dumps(data or {}), content_type="application/json", **AJAX)


class OnlyChicksPlacementTests(ChicksTestCase):
    def setUp(self):
        super().setUp()
        self.grant("chicks_placement_list", view=True, add=True, edit=True,
                   delete=True, upload=True)

    def test_the_register_lists_placements_and_nothing_else(self):
        response = self.client.get(self.url(), **AJAX)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([r["id"] for r in response.json()], [self.placement.id])

    def test_may_open_a_placement_but_not_another_transfer(self):
        self.assertEqual(self.client.get(self.url(self.placement), **AJAX).status_code, 200)
        self.assertEqual(self.client.get(self.url(self.other), **AJAX).status_code, 403)

    def test_may_delete_a_placement_but_not_another_transfer(self):
        self.assertEqual(self.send("delete", self.url(self.other)).status_code, 403)
        self.assertTrue(StockTransfer.objects.filter(id=self.other.id).exists())
        self.assertEqual(self.send("delete", self.url(self.placement)).status_code, 200)
        self.assertFalse(StockTransfer.objects.filter(id=self.placement.id).exists())

    def test_may_create_a_placement_and_only_that(self):
        for name, row in (("feed", self.row(self.feed)),
                          ("chicks to a warehouse", self.row(self.chick, "warehouse"))):
            with self.subTest(row=name):
                response = self.send("post", self.url(), {"rows": [row]})
                self.assertEqual(response.status_code, 403)
        # One bad line refuses the lot: nothing is half saved.
        mixed = self.send("post", self.url(),
                          {"rows": [self.row(self.chick), self.row(self.feed)]})
        self.assertEqual(mixed.status_code, 403)
        self.assertEqual(StockTransfer.objects.count(), 2)
        # And the allowed one really saves.
        allowed = self.send("post", self.url(), {"rows": [self.row(self.chick)]})
        self.assertEqual(allowed.status_code, 201, allowed.content)
        self.assertEqual(StockTransfer.objects.count(), 3)

    def test_cannot_edit_another_transfer_or_turn_a_placement_into_one(self):
        self.assertEqual(
            self.send("put", self.url(self.other), self.row(self.chick)).status_code, 403)
        self.assertEqual(
            self.send("put", self.url(self.placement), self.row(self.feed)).status_code, 403)
        self.placement.refresh_from_db()
        self.assertEqual(self.placement.item_id, self.chick.id)
        changed = self.send("put", self.url(self.placement), self.row(self.chick))
        self.assertEqual(changed.status_code, 200, changed.content)
        self.placement.refresh_from_db()
        self.assertEqual(self.placement.quantity, 10)

    def test_each_right_still_has_to_be_ticked(self):
        self.grant("chicks_placement_list", view=True)
        self.assertEqual(self.send("delete", self.url(self.placement)).status_code, 403)
        self.assertEqual(self.send("post", self.url(),
                                   {"rows": [self.row(self.chick)]}).status_code, 403)
        self.assertEqual(self.send("put", self.url(self.placement),
                                   self.row(self.chick)).status_code, 403)

    def test_save_and_update_apply(self):
        self.grant("chicks_placement_list", view=True, add=True, edit=True,
                   save=False, update=False)
        self.assertEqual(self.send("post", self.url(),
                                   {"rows": [self.row(self.chick)]}).status_code, 403)
        self.assertEqual(self.send("put", self.url(self.placement),
                                   self.row(self.chick)).status_code, 403)

    def test_a_farm_outside_their_scope_stays_closed(self):
        profile = GroupAccessProfile.objects.create(group=self.group, all_farms=False)
        profile.farms.set([])
        # Not theirs at all, so it is answered as not there.
        self.assertEqual(self.send("delete", self.url(self.placement)).status_code, 404)
        self.assertTrue(StockTransfer.objects.filter(id=self.placement.id).exists())

    def test_the_lookups_the_screen_needs_answer(self):
        for name in ("stock_transfer_farm_batches", "stock_transfer_item_lookup",
                     "stock_transfer_stock_lookup"):
            with self.subTest(lookup=name):
                response = self.client.get(
                    reverse(name), {"farm": self.farm.id, "item": self.chick.id,
                                    "location_type": "warehouse",
                                    "location_id": self.store.id,
                                    "date": self.today.isoformat()}, **AJAX)
                self.assertEqual(response.status_code, 200, response.content)

    def test_stock_transfer_screens_stay_closed(self):
        for name in ("stock_transfer_list", "stock_transfer_add"):
            with self.subTest(page=name):
                self.assertNotEqual(self.client.get(reverse(name)).status_code, 200)

    def attach(self, record):
        return self.client.post(
            reverse("stock_transfer_attachments", args=[record.id]),
            {"files": SimpleUploadedFile("a.pdf", b"%PDF-1.4 probe", "application/pdf")},
            **AJAX)

    def test_attaches_to_a_placement_only(self):
        self.assertEqual(self.attach(self.other).status_code, 403)
        self.assertEqual(self.other.attachments.count(), 0)
        self.assertEqual(self.attach(self.placement).status_code, 201)

    def test_upload_must_be_ticked_on_the_row_that_gives_the_right(self):
        self.grant("chicks_placement_list", view=True, add=True, upload=False)
        self.assertEqual(self.attach(self.placement).status_code, 403)
        # A tick elsewhere does not lend itself to this row's Add.
        self.grant("stock_transfer_list", view=True, upload=True)
        self.assertEqual(self.attach(self.placement).status_code, 403)


class StockTransferKeepsItsAccessTests(ChicksTestCase):
    def setUp(self):
        super().setUp()
        self.grant("stock_transfer_list", view=True, add=True, edit=True,
                   delete=True, upload=True)

    def test_sees_and_deletes_any_transfer(self):
        self.assertEqual(len(self.client.get(self.url(), **AJAX).json()), 2)
        self.assertEqual(self.send("delete", self.url(self.other)).status_code, 200)

    def test_still_reaches_a_placement(self):
        self.assertEqual(self.send("delete", self.url(self.placement)).status_code, 200)

    def test_view_alone_plus_chicks_rights_changes_placements_only(self):
        self.grant("stock_transfer_list", view=True)
        self.grant("chicks_placement_list", view=True, delete=True)
        self.assertEqual(len(self.client.get(self.url(), **AJAX).json()), 2)
        self.assertEqual(self.send("delete", self.url(self.other)).status_code, 403)
        self.assertEqual(self.send("delete", self.url(self.placement)).status_code, 200)


class AdminRoleTestCase(TestCase):
    def setUp(self):
        manager_role = Group.objects.create(name="User admins")
        GroupTabPermission.objects.bulk_create([
            GroupTabPermission(group=manager_role, tab_code=tab, can_view=True,
                               can_add=True, can_edit=True, can_delete=True)
            for tab in ALL_TAB_CODES])
        self.manager_role = manager_role
        self.admin_role = Group.objects.create(name="ERP Admin")
        GroupAccessProfile.objects.create(group=self.admin_role, access_type="admin")
        self.plain_role = Group.objects.create(name="Clerks")
        self.manager = User.objects.create_user("manager", password=PASSWORD)
        self.manager.groups.add(manager_role)
        self.admin_user = User.objects.create_user("erpadmin", password=PASSWORD)
        self.admin_user.groups.add(self.admin_role)
        self.clerk = User.objects.create_user("clerk", password=PASSWORD)
        self.boss = User.objects.create_superuser("boss", "b@test.local", PASSWORD)

    def is_admin_role(self, group):
        return GroupAccessProfile.objects.filter(group=group, access_type="admin").exists()

    def save_role(self, group, access_type, name=None):
        data = {"name": name or (group.name if group else "New role"),
                "access_type": access_type}
        if group:
            data["group"] = group.id
        return self.client.post(reverse("user_groups"), data)


class ManagerAndAdminRoleTests(AdminRoleTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.manager)

    def test_cannot_make_a_role_admin(self):
        for group in (self.plain_role, self.manager_role):
            with self.subTest(role=group.name):
                self.save_role(group, "admin")
                self.assertFalse(self.is_admin_role(group))
        self.save_role(None, "admin", name="Sneaky")
        self.assertFalse(Group.objects.filter(name="Sneaky").exists())

    def test_cannot_change_or_delete_an_admin_role(self):
        self.save_role(self.admin_role, "sub_admin", name="Renamed")
        self.admin_role.refresh_from_db()
        self.assertEqual(self.admin_role.name, "ERP Admin")
        self.assertTrue(self.is_admin_role(self.admin_role))
        response = self.client.post(reverse("delete_group"),
                                    {"group_id": self.admin_role.id}, **AJAX)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Group.objects.filter(id=self.admin_role.id).exists())

    def test_can_still_manage_an_ordinary_role(self):
        self.save_role(self.plain_role, "sub_admin", name="Clerks Two")
        self.plain_role.refresh_from_db()
        self.assertEqual(self.plain_role.name, "Clerks Two")

    def test_cannot_give_anyone_an_admin_role(self):
        created = self.client.post(reverse("create_user"), {
            "username": "newadmin", "password": PASSWORD,
            "confirm_password": PASSWORD, "group": self.admin_role.id}, **AJAX)
        self.assertEqual(created.status_code, 403)
        self.assertFalse(User.objects.filter(username="newadmin").exists())
        for target in (self.clerk, self.manager):
            with self.subTest(target=target.username):
                updated = self.client.post(reverse("update_user", args=[target.id]), {
                    "username": target.username, "group": self.admin_role.id,
                    "password": "", "confirm_password": ""}, **AJAX)
                assigned = self.client.post(reverse("assign_groups"), {
                    "user": target.id, "groups[]": [self.admin_role.id]}, **AJAX)
                self.assertEqual((updated.status_code, assigned.status_code), (403, 403))
                self.assertFalse(target.groups.filter(id=self.admin_role.id).exists())

    def test_cannot_take_over_an_admin_account(self):
        response = self.client.post(reverse("update_user", args=[self.admin_user.id]), {
            "username": "erpadmin", "password": "Taken-0ver!99",
            "confirm_password": "Taken-0ver!99", "group": self.plain_role.id}, **AJAX)
        self.assertEqual(response.status_code, 403)
        for name in ("create_user_toggle_active", "create_user_delete"):
            with self.subTest(action=name):
                self.assertEqual(self.client.post(
                    reverse(name, args=[self.admin_user.id]), **AJAX).status_code, 403)
        self.admin_user.refresh_from_db()
        self.assertTrue(self.admin_user.check_password(PASSWORD))
        self.assertTrue(self.admin_user.is_active)

    def test_the_screens_do_not_offer_what_would_be_refused(self):
        page = self.client.get(reverse("user_groups") + "?new=1")
        self.assertNotContains(page, 'value="admin"')
        self.assertNotContains(page, 'data-group-id="%d"' % self.admin_role.id)
        users = self.client.get(reverse("create_user")).content.decode()
        self.assertNotIn('data-username="erpadmin"', users)
        self.assertNotIn('<option value="%d">ERP Admin' % self.admin_role.id, users)

    def test_opening_an_admin_role_offers_no_save(self):
        page = self.client.get(reverse("user_groups") + "?group=%d" % self.admin_role.id)
        self.assertContains(page, "Only a superuser can change an Admin role")
        self.assertNotContains(page, "Update Group")


class SuperuserAndAdminRoleTests(AdminRoleTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.boss)

    def test_makes_assigns_and_removes_admin_roles(self):
        self.save_role(self.plain_role, "admin")
        self.assertTrue(self.is_admin_role(self.plain_role))
        response = self.client.post(reverse("assign_groups"), {
            "user": self.clerk.id, "groups[]": [self.admin_role.id]}, **AJAX)
        self.assertEqual(response.status_code, 200)
        self.client.post(reverse("delete_group"),
                         {"group_id": self.admin_role.id}, **AJAX)
        self.assertFalse(Group.objects.filter(id=self.admin_role.id).exists())

    def test_is_offered_the_admin_choice(self):
        page = self.client.get(reverse("user_groups") + "?new=1")
        self.assertContains(page, 'value="admin"')


class PhoneAdminRoutesTests(AdminRoleTestCase):
    """The phone's admin routes open to any staff account."""

    def call(self, view_name, user, method="post", data=None, **kwargs):
        from rest_framework.test import APIRequestFactory, force_authenticate

        from user import api as user_api

        request = getattr(APIRequestFactory(), method)("/x", data or {}, format="json")
        force_authenticate(request, user=user)
        return getattr(user_api, view_name).as_view()(request, **kwargs)

    def setUp(self):
        super().setUp()
        self.manager.is_staff = True
        self.manager.save(update_fields=["is_staff"])

    def test_staff_cannot_give_or_change_admin_roles(self):
        attempts = {
            "assign": self.call("UserRolesView", self.manager, pk=self.clerk.id,
                                data={"group_ids": [self.admin_role.id]}),
            "strip an admin": self.call("UserRolesView", self.manager,
                                        pk=self.admin_user.id, data={"group_ids": []}),
            "create": self.call("UserCreateView", self.manager, data={
                "username": "viaphone", "password": PASSWORD,
                "group_ids": [self.admin_role.id]}),
            "rename": self.call("RoleView", self.manager, method="patch",
                                pk=self.admin_role.id, data={"name": "Mine"}),
            "delete": self.call("RoleView", self.manager, method="delete",
                                pk=self.admin_role.id),
            "modules": self.call("RoleModuleView", self.manager, pk=self.admin_role.id,
                                 data={"module": "broiler", "enabled": False}),
            "mobile": self.call("RoleMobileModuleView", self.manager,
                                pk=self.admin_role.id,
                                data={"module": "broiler", "enabled": False}),
        }
        for name, response in attempts.items():
            with self.subTest(attempt=name):
                self.assertEqual(response.status_code, 403)
        self.assertFalse(User.objects.filter(username="viaphone").exists())
        self.assertFalse(self.clerk.groups.filter(id=self.admin_role.id).exists())
        self.assertTrue(self.admin_user.groups.filter(id=self.admin_role.id).exists())

    def test_staff_can_still_give_an_ordinary_role(self):
        response = self.call("UserRolesView", self.manager, pk=self.clerk.id,
                             data={"group_ids": [self.plain_role.id]})
        self.assertEqual(response.status_code, 200)

    def test_a_superuser_still_can(self):
        response = self.call("UserRolesView", self.boss, pk=self.clerk.id,
                             data={"group_ids": [self.admin_role.id]})
        self.assertEqual(response.status_code, 200)
