"""Web pages the phone opens in its in-app browser, in place of a screen of its own.

The server lists them (``/auth/permissions`` -> ``web_screens``) so a page added to
``mobile_access.WEB_SCREENS`` shows up in the app's module hubs without an app rebuild. They are
view-only rows on the Mobile Access page, and the login link that opens one is refused to anyone who
may not view it.
"""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from user.access import NAV_GROUPS, iter_tabs
from user.models import GroupMobileAccess, GroupMobileTabPermission, GroupTabPermission
from user.services.mobile_access import (ALL_KEYS, MOBILE_MODULES, NAV_MODULE, PHONE_REPORTS, PHONE_SCREENS,
                                         WEB_HOME_NAV, WEB_SCREEN_TABS, WEB_SCREEN_URLS, WEB_SCREENS,
                                         governed_tabs, unbuilt_by_module, view_only_tabs, web_screen_rows)

PERMISSIONS_URL = "/api/v1/auth/permissions"
LINK_URL = "/api/v1/mobile-report-link"


class WebScreenListTests(TestCase):
    def test_every_entry_is_a_registry_tab_with_a_page(self):
        registry = {code for _nav, _s, code, _l, _e in iter_tabs()}
        for tab, url in WEB_SCREENS:
            with self.subTest(tab=tab):
                self.assertIn(tab, registry)
                reverse(url)  # raises NoReverseMatch for a page that is not there

    def test_none_duplicates_a_screen_the_app_already_has(self):
        native = {tab for _key, tab in PHONE_SCREENS} | {tab for _key, tab in PHONE_REPORTS}
        self.assertFalse(WEB_SCREEN_TABS & native)
        self.assertEqual(len(WEB_SCREENS), len(WEB_SCREEN_TABS), "a tab is listed twice")

    def test_every_page_is_allowed_for_the_in_app_browser(self):
        from user.views import MOBILE_REPORT_URL_NAMES

        for url in WEB_SCREEN_URLS.values():
            with self.subTest(url=url):
                self.assertIn(url, MOBILE_REPORT_URL_NAMES)

    def test_every_page_is_governed_and_view_only(self):
        self.assertTrue(WEB_SCREEN_TABS <= governed_tabs())
        self.assertTrue(WEB_SCREEN_TABS <= view_only_tabs())

    def test_every_page_is_placed_under_a_phone_module(self):
        rows = {r["tab"]: r for r in web_screen_rows()}
        self.assertEqual(set(rows), set(WEB_SCREEN_TABS))
        for tab, row in rows.items():
            with self.subTest(tab=tab):
                self.assertIn(row["module"], ALL_KEYS)
                self.assertTrue(row["title"] and row["section"] and row["icon"])

    def test_a_page_is_filed_under_the_section_name_people_read(self):
        """Visit Analytics is a web page here and a tile of the app's own "Tools & Utilities" section.
        The app skips a page only when the section names match, so the server must not send the
        registry's stored "Utilities" or the page shows up twice."""
        rows = {r["tab"]: r for r in web_screen_rows()}
        self.assertEqual(rows["visit_analytics"]["section"], "Tools & Utilities")
        self.assertNotIn("Utilities", {r["section"] for r in rows.values()})

    def test_alerts_pages_sit_under_users(self):
        for row in web_screen_rows():
            if row["tab"] in ("alert_rule_list", "send_notification", "alert_catalog"):
                self.assertEqual(row["module"], "user")
        self.assertEqual(WEB_HOME_NAV, {"alerts": "user"})

    def test_a_tracking_page_is_not_given_the_route_icon_by_its_section(self):
        icons = {r["tab"]: r["icon"] for r in web_screen_rows()}
        self.assertEqual(icons["tracking_settings"], "cog-outline")
        self.assertEqual(icons["tracking_geofences"], "map-marker-path")
        self.assertEqual(icons["warehouse_mapping"], "sitemap")

    def test_no_web_tab_of_a_phone_module_is_left_without_a_home(self):
        """The reason this list exists: a tab is a phone screen, a phone web page, or named as not built."""
        unbuilt = unbuilt_by_module()
        for key, _title, nav, _icon, _colour in MOBILE_MODULES:
            listed = {r["tab"] for r in unbuilt[key]}
            for tab in NAV_GROUPS.get(nav, set()):
                with self.subTest(tab=tab):
                    self.assertTrue(tab in governed_tabs() or tab in listed)


class WebScreenAccessTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_superuser("ws_admin", "wa@x.com", "Str0ngPass!")
        self.member = User.objects.create_user("ws_member", "wm@x.com", "Str0ngPass!")
        self.group = Group.objects.create(name="Web Screen Staff")
        self.member.groups.add(self.group)

    def grant(self, *tabs):
        for tab in tabs:
            GroupTabPermission.objects.get_or_create(group=self.group, tab_code=tab, defaults={"can_view": True})

    def screens(self, user):
        self.client.force_login(user)
        return self.client.get(PERMISSIONS_URL).json()["data"]["web_screens"]

    def configure(self, **enabled_by_key):
        GroupMobileAccess.objects.filter(group=self.group).delete()
        for index, key in enumerate(ALL_KEYS):
            GroupMobileAccess.objects.create(group=self.group, module_key=key,
                                             enabled=enabled_by_key.get(key, True), position=index)

    def test_an_administrator_gets_every_page(self):
        tabs = {s["tab"] for s in self.screens(self.admin)}
        self.assertEqual(tabs, set(WEB_SCREEN_TABS))

    def test_an_administrator_keeps_the_pages_a_group_of_theirs_has_unticked(self):
        """The app shows an administrator its own screens whatever their group says; the pages go with them."""
        self.admin.groups.add(self.group)
        GroupMobileTabPermission.objects.create(group=self.group, tab_code="visit_analytics", can_view=False,
                                                can_add=False, can_edit=False, can_delete=False)
        self.assertIn("visit_analytics", {s["tab"] for s in self.screens(self.admin)})

    def test_a_row_carries_what_the_hub_needs(self):
        row = next(s for s in self.screens(self.admin) if s["tab"] == "tracking_reports")
        self.assertEqual(row["url_name"], "tracking_reports")
        self.assertEqual(row["module"], "hr")
        self.assertEqual(row["section"], "Employee Trip And Route")
        self.assertEqual(row["title"], "Travelling/Route Reports")

    def test_a_member_gets_only_the_pages_the_matrix_lets_them_view(self):
        self.grant("tracking_reports", "daily_entry_list")
        tabs = {s["tab"] for s in self.screens(self.member)}
        self.assertEqual(tabs, {"tracking_reports"})

    def test_a_member_with_nothing_gets_none(self):
        self.grant("daily_entry_list")
        self.assertEqual(self.screens(self.member), [])

    def test_the_view_tick_of_the_page_is_what_decides_once_the_group_is_set_up(self):
        self.grant("tracking_reports", "team_attendance")
        GroupMobileTabPermission.objects.create(group=self.group, tab_code="tracking_reports", can_view=True,
                                                can_add=False, can_edit=False, can_delete=False)
        GroupMobileTabPermission.objects.create(group=self.group, tab_code="team_attendance", can_view=False,
                                                can_add=False, can_edit=False, can_delete=False)
        tabs = {s["tab"] for s in self.screens(self.member)}
        self.assertEqual(tabs, {"tracking_reports"})

    def test_a_page_the_group_was_not_saved_a_row_for_still_follows_the_web(self):
        """Pages joined the registry after some groups were saved; those groups must not lose anything."""
        self.grant("tracking_reports", "daily_entry_list")
        GroupMobileTabPermission.objects.create(group=self.group, tab_code="daily_entry_list", can_view=True,
                                                can_add=False, can_edit=False, can_delete=False)
        self.assertEqual({s["tab"] for s in self.screens(self.member)}, {"tracking_reports"})

    def test_switching_the_module_off_removes_its_pages(self):
        self.grant("tracking_reports")
        self.configure(hr=False)
        self.assertEqual(self.screens(self.member), [])

    def test_the_alerts_pages_follow_the_users_module_switch(self):
        self.grant("alert_catalog")
        self.configure()
        self.assertEqual({s["tab"] for s in self.screens(self.member)}, {"alert_catalog"})
        self.configure(user=False)
        self.assertEqual(self.screens(self.member), [])

    def test_a_page_has_view_and_nothing_else_in_tab_actions(self):
        self.grant("tracking_reports")
        self.client.force_login(self.member)
        actions = self.client.get(PERMISSIONS_URL).json()["data"]["tab_actions"]["tracking_reports"]
        self.assertTrue(actions["view"])
        self.assertFalse(any(actions[a] for a in ("add", "edit", "delete")))

    def test_mobile_access_gives_each_page_one_view_box(self):
        self.client.force_login(self.admin)
        html = self.client.get(reverse("mobile_access_form"), {"group": self.group.id}).content.decode()
        self.assertIn('name="p_tracking_reports_view"', html)
        self.assertNotIn('name="p_tracking_reports_add"', html)
        self.assertIn('name="p_alert_catalog_view"', html)  # under Users

    def test_saving_stores_a_row_for_a_page(self):
        self.client.force_login(self.admin)
        self.client.post(reverse("mobile_access_form"),
                         {"group": self.group.id, "p_tracking_reports_view": "on"})
        rows = {r.tab_code: r for r in GroupMobileTabPermission.objects.filter(group=self.group)}
        self.assertTrue(rows["tracking_reports"].can_view)
        self.assertFalse(rows["team_attendance"].can_view)


class WebScreenLinkTests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.admin = User.objects.create_superuser("wl_admin", "la@x.com", "Str0ngPass!")
        self.member = User.objects.create_user("wl_member", "lm@x.com", "Str0ngPass!")
        self.group = Group.objects.create(name="Link Staff")
        self.member.groups.add(self.group)

    def link(self, user, name):
        self.client.force_login(user)
        return self.client.get(LINK_URL, {"report": name})

    def test_a_page_opens_for_someone_who_may_view_it(self):
        GroupTabPermission.objects.create(group=self.group, tab_code="tracking_reports", can_view=True)
        response = self.link(self.member, "tracking_reports")
        self.assertEqual(response.status_code, 200)
        self.assertIn("mobile-login", response.json()["data"]["url"] if "data" in response.json() else response.json()["url"])

    def test_it_is_refused_for_someone_who_may_not(self):
        GroupTabPermission.objects.create(group=self.group, tab_code="daily_entry_list", can_view=True)
        self.assertEqual(self.link(self.member, "tracking_reports").status_code, 403)

    def test_an_administrator_may_open_any_of_them(self):
        for name in WEB_SCREEN_URLS.values():
            with self.subTest(name=name):
                self.assertEqual(self.link(self.admin, name).status_code, 200)

    def test_a_namespaced_page_resolves(self):
        self.assertEqual(self.link(self.admin, "alerthub:alert_catalog").status_code, 200)

    def test_a_name_that_is_not_listed_is_refused(self):
        self.assertEqual(self.link(self.admin, "admin:index").status_code, 400)
        self.assertEqual(self.link(self.admin, "").status_code, 400)

    def test_the_redeeming_view_lands_on_a_listed_page(self):
        from django.core import signing

        from user.views import MOBILE_LOGIN_SALT

        token = signing.TimestampSigner(salt=MOBILE_LOGIN_SALT).sign(str(self.admin.pk))
        for name in ("tracking_reports", "alerthub:alert_catalog"):
            with self.subTest(name=name):
                response = self.client.get(reverse("mobile_login_link"),
                                           {"token": token, "next": reverse(name)})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response["Location"], reverse(name))
