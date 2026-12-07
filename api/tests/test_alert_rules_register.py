"""Alert Configuration on the phone API (read-only).

The rules decide who is told what, and by which channel, so the phone lists them and shows how each
is set but leaves changing them to the web page. The register must answer to the web tab.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from alerthub.catalog import BY_KEY
from alerthub.models import AlertRule
from api.permissions import MODEL_TABS
from user.services import mobile_access

PATH = "alerts/rules"


def rows(resp):
    body = resp.json()
    data = body.get("data", body) if isinstance(body, dict) else body
    if isinstance(data, dict):
        data = data.get("results", data)
    return data


class Base(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("ruleadmin", "r@x.com", "Str0ngPass!")
        self.client.force_login(self.admin)
        key = next(iter(BY_KEY))
        self.rule = AlertRule.objects.create(name="High mortality - supervisors", rule_key=key,
                                             threshold="1.500", priority="high")
        self.rule.notify_groups.add(Group.objects.create(name="Supervisors"))

    def get(self, **params):
        return self.client.get(f"/api/v1/{PATH}/", params)


class WiringTests(TestCase):
    def test_the_register_answers_to_its_web_tab(self):
        self.assertEqual(MODEL_TABS["alerthub.AlertRule"], "alert_rule_list")

    def test_it_is_a_phone_screen_not_a_browser_page(self):
        self.assertIn("alert_rule_list", mobile_access.SCREEN_TABS)
        self.assertNotIn("alert_rule_list", mobile_access.WEB_SCREEN_TABS)

    def test_send_notification_and_catalogue_stay_in_the_browser(self):
        for tab in ("send_notification", "alert_catalog"):
            self.assertIn(tab, mobile_access.WEB_SCREEN_TABS, tab)


class ListTests(Base):
    def test_the_rule_is_listed_with_its_setting(self):
        # A migration seeds default rules, so look for ours among them.
        mine = [r for r in rows(self.get()) if r["id"] == self.rule.pk]
        self.assertEqual([r["name"] for r in mine], ["High mortality - supervisors"])
        self.assertEqual(mine[0]["priority"], "high")
        self.assertEqual(str(mine[0]["threshold"]), "1.500")

    def test_the_recipient_sets_are_left_to_the_web_page(self):
        listed = next(r for r in rows(self.get()) if r["id"] == self.rule.pk)
        for name in ("notify_groups", "notify_branches", "notify_org_centres", "notify_farms",
                     "notify_warehouses"):
            self.assertNotIn(name, listed)

    def test_search_finds_a_rule_by_name(self):
        self.assertEqual(len(rows(self.get(search="mortality"))), 1)
        self.assertEqual(len(rows(self.get(search="nothing-like-this"))), 0)


class ReadOnlyTests(Base):
    def test_nothing_can_be_written_through_the_phone(self):
        create = self.client.post(f"/api/v1/{PATH}/", {}, content_type="application/json")
        self.assertEqual(create.status_code, 405)
        for verb in (self.client.delete, ):
            self.assertIn(verb(f"/api/v1/{PATH}/{self.rule.pk}/").status_code, (404, 405))
        patch = self.client.patch(f"/api/v1/{PATH}/{self.rule.pk}/", {"threshold": "9"},
                                  content_type="application/json")
        self.assertEqual(patch.status_code, 405)
        self.rule.refresh_from_db()
        self.assertEqual(str(self.rule.threshold), "1.500")


class AccessTests(Base):
    def test_someone_without_the_tab_is_refused(self):
        from django.core.cache import cache

        from user.models import GroupTabPermission

        cache.clear()
        plain = get_user_model().objects.create_user("nobody", "n@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Items Only")
        plain.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="items", can_view=True)
        self.client.force_login(plain)
        self.assertEqual(self.get().status_code, 403)
