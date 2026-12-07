"""Environmental Monitoring Hubs, Sensors and Alerts on the phone API.

These were web pages the phone opened in a browser; they are native, read-only lists now. A hub's
api_token is the collector's password for posting readings, so it must never leave the server, and
the registers must answer to their own web tabs.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from api.permissions import MODEL_TABS
from environmental_monitoring.models import Alert, Hub, Sensor
from user.services import mobile_access

PATHS = {
    "environmental/hubs": ("environmental_monitoring.Hub", "env_hub_list"),
    "environmental/sensors": ("environmental_monitoring.Sensor", "env_sensor_list"),
    "environmental/alerts": ("environmental_monitoring.Alert", "env_alert_list"),
}


def rows(resp):
    body = resp.json()
    data = body.get("data", body) if isinstance(body, dict) else body
    if isinstance(data, dict):
        data = data.get("results", data)
    return data


class Base(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("envadmin", "e@x.com", "Str0ngPass!")
        self.client.force_login(self.admin)
        self.hub = Hub.objects.create(name="Setter Room 1", ip_address="192.168.1.50", status="online")
        self.sensor = Sensor.objects.create(
            hub=self.hub, device_id="dev-1", alias="Rack A", temperature_c=37.5,
            humidity_pct=55, battery_pct=80, status="online")
        self.alert = Alert.objects.create(
            sensor=self.sensor, hub=self.hub, alert_type="temp_high", message="Rack A is 39.1 C")

    def get(self, path, **params):
        return self.client.get(f"/api/v1/{path}/", params)


class WiringTests(TestCase):
    def test_each_register_answers_to_its_web_tab(self):
        for path, (label, tab) in PATHS.items():
            self.assertEqual(MODEL_TABS[label], tab, path)

    def test_they_are_phone_screens_not_browser_pages(self):
        for _path, (_label, tab) in PATHS.items():
            self.assertIn(tab, mobile_access.SCREEN_TABS, tab)
            self.assertNotIn(tab, mobile_access.WEB_SCREEN_TABS, tab)

    def test_the_other_environmental_pages_stay_in_the_browser(self):
        # Dashboard / Tapo account / default thresholds are not built natively.
        for tab in ("env_dashboard", "env_tapo_account", "env_default_thresholds"):
            self.assertIn(tab, mobile_access.WEB_SCREEN_TABS, tab)


class ListTests(Base):
    def test_hub_sensor_and_alert_are_listed(self):
        hubs = rows(self.get("environmental/hubs"))
        sensors = rows(self.get("environmental/sensors"))
        alerts = rows(self.get("environmental/alerts"))
        self.assertEqual([h["name"] for h in hubs], ["Setter Room 1"])
        self.assertEqual(sensors[0]["alias"], "Rack A")
        self.assertEqual(sensors[0]["hub_label"], str(self.hub))
        self.assertEqual(alerts[0]["alert_type"], "temp_high")

    def test_the_hub_token_never_leaves_the_server(self):
        self.assertTrue(self.hub.api_token)
        listed = rows(self.get("environmental/hubs"))[0]
        self.assertNotIn("api_token", listed)
        detail = self.client.get(f"/api/v1/environmental/hubs/{self.hub.pk}/")
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn(self.hub.api_token, detail.content.decode())

    def test_search_finds_a_sensor_by_its_hub_name(self):
        self.assertEqual(len(rows(self.get("environmental/sensors", search="Setter Room"))), 1)
        self.assertEqual(len(rows(self.get("environmental/sensors", search="nothing-like-this"))), 0)


class ReadOnlyTests(Base):
    def test_nothing_can_be_written_through_the_phone(self):
        for path in PATHS:
            create = self.client.post(f"/api/v1/{path}/", {}, content_type="application/json")
            self.assertEqual(create.status_code, 405, (path, create.content))
            delete = self.client.delete(f"/api/v1/{path}/1/")
            self.assertIn(delete.status_code, (404, 405), path)
        self.assertTrue(Alert.objects.filter(pk=self.alert.pk).exists())


class AccessTests(Base):
    def test_someone_without_the_tab_is_refused(self):
        from django.contrib.auth.models import Group
        from django.core.cache import cache

        from user.models import GroupTabPermission

        cache.clear()
        plain = get_user_model().objects.create_user("nobody", "n@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Items Only")
        plain.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="items", can_view=True)
        self.client.force_login(plain)
        for path in PATHS:
            self.assertEqual(self.get(path).status_code, 403, path)
