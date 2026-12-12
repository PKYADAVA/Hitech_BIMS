"""The phone's Home is built from the same answers as the web dashboard."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from user.services.dashboard_widgets import dashboard_panels


class PhoneDashboardTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("home_admin", "h@x.com", "Str0ngPass!")

    def get(self, path, user=None):
        self.client.force_login(user or self.admin)
        return self.client.get(f"/api/v1/{path}")

    def data(self, path):
        response = self.get(path)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        return body.get("data", body)

    def test_the_blocks_and_their_order_are_the_web_pages(self):
        body = self.data("dashboard-panels")
        self.assertEqual(body["panels"], dashboard_panels(self.admin))
        self.assertEqual(body["widgets_order"], body["panels"]["action_required"])

    def test_field_team_gives_the_counts_and_the_people(self):
        body = self.data("field-team")
        self.assertIn("online", body["tiles"])
        self.assertIn("not_tracked", body["tiles"])
        self.assertEqual(body["employees"], [])

    def test_field_team_offers_the_filters_and_tools(self):
        body = self.data("field-team")
        self.assertEqual(sorted(body["options"]), ["designations", "groups", "warehouses"])
        self.assertEqual(body["can"], {"routes": True, "farms": True, "sync": True})

    def test_route_and_farms_answer(self):
        from hr.models import Employee

        employee = Employee.objects.create(full_name="Field Person")
        route = self.data(f"field-team/route?employee={employee.pk}")
        self.assertIsNone(route["route"])
        self.assertEqual(self.data("field-team/farms?farm_status=active")["farms"], [])
        self.assertEqual(self.get("field-team/route?employee=999999").status_code, 404)

    def test_sync_is_the_web_pages(self):
        from tracking.models import TrackingSettings

        settings_row = TrackingSettings.get_solo()
        settings_row.enabled = False
        settings_row.save()
        self.client.force_login(self.admin)
        response = self.client.post("/api/v1/field-team/sync", {}, content_type="application/json")
        self.assertEqual(response.status_code, 400, response.content)

    def test_viewing_the_block_does_not_grant_its_tools(self):
        from django.contrib.auth.models import Group

        from user.models import GroupTabPermission

        watcher = get_user_model().objects.create_user("home_watcher", "w@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Watch only")
        watcher.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="tracking_dashboard", can_view=True)
        self.assertEqual(self.get("field-team", watcher).json()["data"]["can"],
                         {"routes": False, "farms": False, "sync": False})
        self.assertEqual(self.get("field-team/route?employee=1", watcher).status_code, 403)
        self.assertEqual(self.get("field-team/farms", watcher).status_code, 403)
        self.client.force_login(watcher)
        self.assertEqual(self.client.post("/api/v1/field-team/sync").status_code, 403)

    def test_field_team_is_refused_without_the_tracking_right(self):
        from django.contrib.auth.models import Group

        from user.models import GroupTabPermission

        clerk = get_user_model().objects.create_user("home_clerk", "c@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Entry only")
        clerk.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="daily_entry_list", can_view=True)
        self.assertEqual(self.get("field-team", clerk).status_code, 403)
        self.client.logout()
        self.assertIn(self.client.get("/api/v1/field-team").status_code, (401, 403))
