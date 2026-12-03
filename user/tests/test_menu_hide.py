"""Hiding a module, section or tab from the menu leaves the rights alone.

The point of the setting is that an entry can be taken out of the list without
the person losing what they may do: the permission rows, the rights checks and
the address all stay as they were.
"""
from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from user.access import (ACTIONS, ALL_TAB_CODES, MENU_KEY_TABS, NAV_GROUPS,
                         allowed_nav_groups, allowed_view_tabs, clean_menu_keys,
                         iter_tabs, menu_key, menu_view_tabs, section_key,
                         user_can)
from user.models import (GroupAccessProfile, GroupTabPermission, UserProfile,
                         UserTabPermission)

# Two tabs of one section, and one from another module, read from the registry
# so the tests do not go stale when a screen is renamed.
_TABS = list(iter_tabs())
NAV, SECTION, TAB_A = _TABS[0][0], _TABS[0][1], _TABS[0][2]
TAB_B = next(code for nav, sec, code, *_ in _TABS if (nav, sec) == (NAV, SECTION) and code != TAB_A)
OTHER_NAV, TAB_C = next((nav, code) for nav, _sec, code, *_ in _TABS if nav != NAV)
SEC_KEY = menu_key("sec", section_key(NAV, SECTION))


class MenuHideTests(TestCase):
    def role(self, name, tabs, hidden=()):
        role = Group.objects.create(name=name)
        for tab in tabs:
            GroupTabPermission.objects.create(
                group=role, tab_code=tab, can_view=True, can_add=True, can_edit=True)
        GroupAccessProfile.objects.create(group=role, menu_hidden=list(hidden))
        return role

    def person(self, name, *roles):
        user = User.objects.create_user(name, password="pw12345!")
        user.groups.set(roles)
        return user

    # ---- the keys ------------------------------------------------------------

    def test_every_key_covers_real_tabs(self):
        for key, tabs in MENU_KEY_TABS.items():
            with self.subTest(key=key):
                self.assertTrue(tabs and tabs <= ALL_TAB_CODES)

    def test_unknown_keys_are_dropped_and_the_rest_sorted(self):
        self.assertEqual(clean_menu_keys(["tab:nope", "junk", menu_key("tab", TAB_B), menu_key("tab", TAB_A)]),
                         sorted([menu_key("tab", TAB_A), menu_key("tab", TAB_B)]))

    # ---- what the menu lists -------------------------------------------------

    def test_a_hidden_tab_leaves_the_menu_but_not_the_rights(self):
        user = self.person("p", self.role("r", [TAB_A, TAB_B], [menu_key("tab", TAB_A)]))
        self.assertEqual(menu_view_tabs(user), {TAB_B})
        self.assertEqual(allowed_view_tabs(user), {TAB_A, TAB_B})
        for action in ("view", "add", "edit"):
            self.assertTrue(user_can(user, TAB_A, action), action)

    def test_hiding_a_section_hides_every_tab_in_it(self):
        user = self.person("p", self.role("r", [TAB_A, TAB_B, TAB_C], [SEC_KEY]))
        listed = menu_view_tabs(user)
        self.assertNotIn(TAB_A, listed)
        self.assertNotIn(TAB_B, listed)
        self.assertIn(TAB_C, listed)

    def test_hiding_a_module_takes_its_dropdown_out_of_the_bar(self):
        user = self.person("p", self.role("r", [TAB_A, TAB_C], [menu_key("nav", NAV)]))
        listed = menu_view_tabs(user)
        self.assertNotIn(NAV, allowed_nav_groups(user, listed))
        self.assertIn(OTHER_NAV, allowed_nav_groups(user, listed))
        self.assertIn(NAV, allowed_nav_groups(user))            # the rights still reach it

    def test_untick_brings_it_back(self):
        role = self.role("r", [TAB_A], [menu_key("tab", TAB_A)])
        user = self.person("p", role)
        self.assertEqual(menu_view_tabs(user), set())
        GroupAccessProfile.objects.filter(group=role).update(menu_hidden=[])
        self.assertEqual(menu_view_tabs(user), {TAB_A})

    def test_nobody_else_is_affected(self):
        self.role("hides", [TAB_A], [menu_key("tab", TAB_A)])
        other = self.person("o", self.role("plain", [TAB_A]))
        self.assertEqual(menu_view_tabs(other), {TAB_A})

    # ---- people with several roles ------------------------------------------

    def test_one_role_cannot_hide_what_another_gives(self):
        user = self.person("p",
                           self.role("hides", [TAB_A], [menu_key("tab", TAB_A)]),
                           self.role("shows", [TAB_A]))
        self.assertIn(TAB_A, menu_view_tabs(user))

    def test_a_role_that_does_not_grant_the_tab_does_not_decide_it(self):
        user = self.person("p",
                           self.role("hides", [TAB_A], [menu_key("tab", TAB_A)]),
                           self.role("other", [TAB_C]))
        self.assertNotIn(TAB_A, menu_view_tabs(user))
        self.assertIn(TAB_C, menu_view_tabs(user))

    # ---- people with their own matrix ---------------------------------------

    def test_a_person_with_their_own_matrix_uses_their_own_list(self):
        user = self.person("p", self.role("hides", [TAB_A], [menu_key("tab", TAB_A)]))
        UserTabPermission.objects.create(user=user, tab_code=TAB_A, can_view=True)
        UserTabPermission.objects.create(user=user, tab_code=TAB_B, can_view=True)
        UserProfile.objects.update_or_create(
            user=user, defaults={"individual_permissions": True,
                                 "menu_hidden": [menu_key("tab", TAB_B)]})
        self.assertEqual(menu_view_tabs(user), {TAB_A})           # the role's list is not theirs
        self.assertEqual(allowed_view_tabs(user), {TAB_A, TAB_B})

    # ---- administrators ------------------------------------------------------

    def test_a_superuser_always_sees_everything_listed(self):
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        boss.groups.add(self.role("hides", [TAB_A], [menu_key("nav", NAV)]))
        self.assertEqual(menu_view_tabs(boss), allowed_view_tabs(boss))

    def test_an_admin_role_always_sees_everything_listed(self):
        role = self.role("admins", [TAB_A], [menu_key("nav", NAV)])
        GroupAccessProfile.objects.filter(group=role).update(access_type="admin")
        admin = self.person("a", role)
        self.assertEqual(menu_view_tabs(admin), allowed_view_tabs(admin))

    # ---- on the page ---------------------------------------------------------

    def test_the_link_is_gone_from_the_page_and_the_address_still_opens(self):
        url = reverse("change_requests")
        role = self.role("r", ["change_requests", TAB_C])
        user = self.person("p", role)
        self.client.force_login(user)
        self.assertIn('href="%s"' % url, self.client.get(reverse("home")).content.decode())

        GroupAccessProfile.objects.filter(group=role).update(
            menu_hidden=[menu_key("tab", "change_requests")])
        page = self.client.get(reverse("home"))
        self.assertNotIn('href="%s"' % url, page.content.decode())
        self.assertNotEqual(self.client.get(url).status_code, 403)   # the right is intact

    # ---- saving --------------------------------------------------------------

    def test_the_role_form_saves_the_hide_list_and_not_the_rights(self):
        role = self.role("r", [TAB_A, TAB_B])
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(boss)
        response = self.client.post(reverse("user_groups"), {
            "group": role.id, "name": role.name, "access_type": "sub_admin",
            "perm_%s_view" % TAB_A: "on", "perm_%s_view" % TAB_B: "on",
            "menu_hide": [menu_key("tab", TAB_A), SEC_KEY, "tab:not-a-tab"]})
        self.assertEqual(response.status_code, 302)
        profile = GroupAccessProfile.objects.get(group=role)
        self.assertEqual(profile.menu_hidden, sorted([menu_key("tab", TAB_A), SEC_KEY]))
        self.assertEqual(set(GroupTabPermission.objects.filter(group=role)
                             .values_list("tab_code", flat=True)), {TAB_A, TAB_B})

    def test_the_form_shows_what_is_hidden_ticked(self):
        role = self.role("r", [TAB_A], [menu_key("tab", TAB_A)])
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(boss)
        html = self.client.get(reverse("user_groups"), {"group": role.id}).content.decode()
        self.assertIn('name="menu_hide" value="%s" checked' % menu_key("tab", TAB_A), html)
        self.assertIn('name="menu_hide" value="%s" ' % menu_key("tab", TAB_B), html)
        self.assertNotIn('name="menu_hide" value="%s" checked' % menu_key("tab", TAB_B), html)

    def test_the_persons_form_saves_their_own_hide_list(self):
        person = self.person("p")
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(boss)
        response = self.client.post(reverse("create_user_permissions", args=[person.id]), {
            "individual_permissions": "on", "perm_%s_view" % TAB_A: "on",
            "menu_hide": [menu_key("nav", NAV)]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(UserProfile.objects.get(user=person).menu_hidden, [menu_key("nav", NAV)])
        self.assertTrue(user_can(person, TAB_A, "view"))
