"""Who may do what, whose devices they see, what the API gives out, and the pages."""
import re
from datetime import timedelta

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from security import policy as policies
from security.models import DevicePolicy, LoginHistory, SecurityLog, Session, SignInRule

from .base import PASSWORD, Base, Phone


class PermissionTests(Base):
    def signed_in(self, username, *codes):
        self.staff(username, *codes)
        phone = Phone(f"{username}-phone")
        self.assertEqual(phone.sign_in(username).status_code, 200)
        return phone

    def test_without_permission_nothing_is_allowed(self):
        theirs = Phone()
        theirs.sign_in()
        device, session = self.device(), self.active().get()
        plain = self.signed_in("plain")
        for path in ("devices", "sessions", "sessions/export", "summary", "signin-rules", "policies",
                     "audit-logs", "login-history", "role-permissions"):
            self.assertEqual(plain.get(f"security/{path}").status_code, 403, path)
        for action in ("approve", "reject", "block", "trust", "revoke"):
            self.assertEqual(plain.post(f"security/devices/{action}",
                                        {"device_id": device.pk}).status_code, 403, action)
        self.assertEqual(plain.post("security/sessions/revoke",
                                    {"session_ids": [session.pk]}).status_code, 403)
        self.assertEqual(plain.post("security/sessions/revoke-all", {}).status_code, 403)
        self.assertEqual(plain.put(f"security/signin-rules/{self.asha.pk}",
                                   {"app_only": True}).status_code, 403)
        self.assertEqual(plain.put("security/policies",
                                   {"values": {"enable_web_login": False}}).status_code, 403)
        self.assertEqual(theirs.get("auth/me").status_code, 200)
        self.assertFalse(SignInRule.objects.exists())

    def test_each_permission_opens_only_its_own(self):
        Phone().sign_in()
        device = self.device()
        hr = self.signed_in("hr", "devices.view", "audit.view")
        self.assertEqual(hr.get("security/devices").status_code, 200)
        self.assertEqual(hr.get("security/login-history").status_code, 200)
        self.assertEqual(hr.get("security/audit-logs").status_code, 200)
        self.assertEqual(hr.get("security/sessions").status_code, 403)
        self.assertEqual(hr.post("security/devices/block", {"device_id": device.pk}).status_code, 403)

        blocker = self.signed_in("blocker", "devices.block")
        self.assertEqual(blocker.post("security/devices/block", {"device_id": device.pk}).status_code, 200)
        self.assertEqual(blocker.post("security/devices/revoke", {"device_id": device.pk}).status_code, 403)

    def test_nobody_reaches_above_themselves(self):
        editor = self.signed_in("editor", "rules.manage", "devices.approve", "sessions.logout",
                                "sessions.logout_all", "devices.view")
        self.admin()
        owner_session = self.active(self.owner).get()
        self.assertEqual(editor.put(f"security/signin-rules/{self.owner.pk}",
                                    {"max_devices": 1}).status_code, 403)
        self.assertEqual(editor.post("security/sessions/revoke",
                                     {"session_ids": [owner_session.pk]}).status_code, 403)
        editor.post("security/sessions/revoke-all", {})
        self.assertEqual(self.admin().get("auth/me").status_code, 200)
        me = editor.get("security/me").json()["data"]
        own = editor.put(f"security/signin-rules/{self.asha.pk}", {"max_devices": 2})
        self.assertEqual((own.status_code, me["is_admin"]), (200, False))
        self.assertEqual(editor.put(f"security/signin-rules/{User.objects.get(username='editor').pk}",
                                    {"max_devices": 9}).status_code, 403)

    def test_anybody_sees_and_ends_their_own(self):
        first, second = Phone("phone-1"), Phone("phone-2")
        first.sign_in()
        second.sign_in()
        mine = self.data(first.get("security/mine"))
        self.assertEqual((len(mine["devices"]), len(mine["sessions"])), (2, 2))
        self.assertEqual([s["current"] for s in mine["sessions"]].count(True), 1)
        self.assertEqual(first.get(f"security/login-history?user_id={self.asha.pk}").status_code, 200)
        other = [s["id"] for s in mine["sessions"] if not s["current"]]
        self.assertEqual(self.data(first.post("security/sessions/revoke",
                                              {"session_ids": other}))["revoked"], 1)
        self.assertEqual(second.get("auth/me").status_code, 401)

    def test_a_warehouse_limit_narrows_what_is_seen(self):
        from unittest import mock

        Phone().sign_in()
        manager = self.signed_in("manager", "devices.view", "sessions.view")
        with mock.patch("user.services.scoping.allowed_ids",
                        side_effect=lambda user, key: [] if key == "sectors" else None):
            names = {row["username"] for row in self.data(manager.get("security/devices"))["rows"]}
            self.assertEqual(names, {"manager"})
            self.assertEqual(manager.get(f"security/devices/{self.device().pk}").status_code, 404)
            self.assertEqual(self.data(manager.get("security/summary"))["registered_devices"], 1)

    def test_only_an_administrator_gives_permissions(self):
        role = Group.objects.create(name="HR Manager")
        listed = self.data(self.admin().get("security/role-permissions"))
        row = next(r for r in listed["roles"] if r["id"] == role.pk)
        self.assertEqual(row["codes"], [])
        self.assertIn("audit.view", row["suggested"])
        self.data(self.admin().put("security/role-permissions",
                                   {"group_id": role.pk, "codes": ["devices.view"]}))
        self.assertEqual(list(role.permissions.values_list("codename", flat=True)), ["devices.view"])
        holder = self.signed_in("holder", "policies.manage", "rules.manage")
        self.assertEqual(holder.put("security/role-permissions",
                                    {"group_id": role.pk, "codes": []}).status_code, 403)


class AppMenuTests(Base):
    """What the app is told it may show."""

    def menu(self, username):
        phone = Phone(f"{username}-phone")
        self.assertEqual(phone.sign_in(username).status_code, 200)
        data = self.data(phone.get("auth/permissions"))
        return set(data["tabs"]), set(data["nav_groups"])

    def test_the_security_screens_follow_their_own_permissions(self):
        ours = {"signed_in_devices", "sign_in_rules", "device_policy"}
        self.staff("viewer", "devices.view")
        tabs, navs = self.menu("viewer")
        self.assertEqual(tabs & ours, {"signed_in_devices"})
        self.assertIn("user", navs)
        User.objects.create_user("plain", password=PASSWORD)
        self.assertEqual(self.menu("plain")[0] & ours, set())
        self.assertEqual(self.menu("owner")[0] & ours, ours)


class ApiTests(Base):
    def test_token_hashes_are_never_sent(self):
        Phone().sign_in()
        hashed = self.active().get().session_token_hash
        for path in ("devices", "sessions", "sessions/export", f"devices/{self.device().pk}", "mine"):
            self.assertNotIn(hashed.encode(), self.admin().get(f"security/{path}").content, path)

    def test_search_filter_and_paging(self):
        Phone("phone-1", name="Redmi Note").sign_in()
        Phone("phone-2", name="Pixel").sign_in()
        self.assert_in(self.browser())
        rows = lambda query: self.data(self.admin().get(f"security/sessions?{query}"))["rows"]
        self.assertEqual([r["device_name"] for r in rows("search=redmi")], ["Redmi Note"])
        self.assertEqual([r["username"] for r in rows("channel=web")], ["asha"])
        self.assertEqual(len(rows("trust=trusted")), 0)
        self.assertEqual(rows("state=revoked"), [])
        page = self.data(self.admin().get("security/sessions?page_size=1&page=2&sort=user"))
        self.assertEqual((len(page["rows"]), page["total"], page["page"]), (1, 4, 2))

    def test_figures(self):
        Phone().sign_in()
        self.rule(lock_to_one_phone=True)
        data = self.data(self.admin().get("security/summary"))
        self.assertEqual(
            (data["active_sessions"], data["registered_users"], data["registered_devices"],
             data["untrusted_devices"], data["locked_users"]), (2, 2, 2, 2, 1))

    def test_a_typed_name_cannot_run_as_a_formula_in_the_export(self):
        Phone(name="=1+1").sign_in()
        self.assertIn(b"'=1+1", self.admin().get("security/sessions/export").content)

    def test_bad_input_is_answered_not_crashed(self):
        for path, body in (("security/sessions/revoke", {"session_ids": "1"}),
                           ("security/devices/block", {"device_id": "x"}),
                           ("security/sessions/revoke-all", {"user_id": 999999})):
            self.assertIn(self.admin().post(path, body).status_code, (400, 404), path)
        self.assertEqual(self.admin().get("security/devices?page=zz&page_size=zz").status_code, 200)


class ExportTests(Base):
    LISTS = (("sessions", "Signed-in On"), ("devices", "Registered On"),
             ("login-history", "Event"), ("audit-logs", "Done By"))

    def test_every_list_can_be_saved_as_a_file(self):
        Phone().sign_in()
        self.decide("trust", self.device())
        for name, heading in self.LISTS:
            response = self.admin().get(f"security/{name}/export")
            self.assertEqual(response.status_code, 200, name)
            self.assertIn("attachment", response["Content-Disposition"])
            text = response.content.decode("utf-8-sig")
            self.assertIn(heading, text.splitlines()[0], name)
            self.assertIn("asha", text, name)
            self.assertNotIn(self.active().get().session_token_hash, text)

    def test_the_file_follows_the_search_and_the_permission(self):
        Phone().sign_in()
        self.assertNotIn(b"asha", self.admin().get("security/devices/export?search=nobody").content)
        self.staff("viewer", "devices.view")
        viewer = Phone("viewer-phone")
        viewer.sign_in("viewer")
        self.assertEqual(viewer.get("security/devices/export").status_code, 200)
        for name in ("sessions", "login-history", "audit-logs"):
            self.assertEqual(viewer.get(f"security/{name}/export").status_code, 403, name)


class DefaultTests(Base):
    """Nothing is restricted until somebody changes a setting."""

    def test_every_restriction_starts_off(self):
        self.assertEqual(policies.load().as_dict(), {
            "enable_web_login": True, "enable_android_login": True,
            "require_device_registration": False, "require_trusted_device": False,
            "require_admin_approval": False, "default_max_devices": 0, "session_expiry_hours": 0,
            "idle_timeout_minutes": 0, "min_app_version": "",
            "force_logout_after_password_change": False, "allow_admin_override": True,
            "allow_device_reregistration": True,
        })
        self.assertFalse(DevicePolicy.objects.exists())
        self.assertFalse(SignInRule.objects.exists())

    def test_so_sign_in_works_as_it_did(self):
        phones = [Phone(f"phone-{n}") for n in range(4)] + [Phone(phone_id="", version="")]
        for phone in phones:
            self.assertEqual(phone.sign_in().status_code, 200)
        clients = [self.browser(), self.browser()]
        for client in clients:
            self.assert_in(client)
        # A password change and a long quiet spell end nothing by themselves.
        self.asha.refresh_from_db()
        self.asha.set_password("An0ther-pass-2")
        self.asha.save()
        Session.objects.update(last_activity_at=timezone.now() - timedelta(hours=6))
        for phone in phones:
            self.assertEqual(phone.get("auth/me").status_code, 200)
        self.assertEqual(Session.objects.filter(user=self.asha, expires_at__isnull=False).count(), 0)


class AuditTests(Base):
    def test_every_decision_is_recorded_and_cannot_be_changed(self):
        Phone().sign_in()
        self.decide("trust", self.device())
        self.decide("block", self.device())
        self.decide("approve", self.device())
        self.decide("revoke", self.device())
        self.rule(app_only=True)
        self.policy(idle_timeout_minutes=60)
        actions = set(SecurityLog.objects.values_list("action", flat=True))
        for action in ("device_registered", "device_trust", "device_blocked", "device_approved",
                       "device_revoked", "rule_changed", "policy_idle_timeout_minutes"):
            self.assertIn(action, actions)
        entry = SecurityLog.objects.filter(action="device_blocked").get()
        self.assertEqual((entry.performed_by, entry.affected_user), (self.owner, self.asha))
        self.assertIsNotNone(entry.ip_address)
        for change in (entry.save, entry.delete,
                       lambda: SecurityLog.objects.update(action="x"),
                       lambda: SecurityLog.objects.all().delete()):
            with self.assertRaises(TypeError):
                change()

    def test_cleaning_up_keeps_the_audit_log(self):
        Phone().sign_in()
        LoginHistory.objects.update(event_time="2020-01-01T00:00:00Z")
        Session.objects.update(last_activity_at="2020-01-01T00:00:00Z")
        before = SecurityLog.objects.count()
        call_command("security_cleanup", "--days", "365", verbosity=0)
        self.assertFalse(LoginHistory.objects.exists())
        self.assertFalse(Session.objects.exists())
        self.assertEqual(SecurityLog.objects.count(), before)


class PageTests(Base):
    def test_the_three_tabs(self):
        client = self.browser("owner")
        for name, marker in (("signed_in_devices", "Force Logout All"),
                             ("sign_in_rules", "Lock to One Phone"),
                             ("device_policy", "Reset to Defaults")):
            self.assertContains(client.get(reverse(name)), marker)

    def test_the_menu_row_has_one_entry_and_the_page_has_the_tabs(self):
        page = self.browser("owner").get(reverse("sign_in_rules")).content.decode()
        in_row = re.findall(r'<li class="subnav-tab"><a[^>]*href="(/security/[^"]*)"', page)
        self.assertEqual(in_row, [reverse("signed_in_devices")])
        on_page = re.findall(r'<a class="nav-link[^"]*" href="(/security/[^"]*)"', page)
        self.assertEqual(on_page, [reverse(name) for name in
                                   ("signed_in_devices", "sign_in_rules", "device_policy")])

    def test_a_tab_needs_its_permission(self):
        self.staff("viewer", "devices.view")
        client = self.browser("viewer")
        self.assertEqual(client.get(reverse("signed_in_devices")).status_code, 200)
        self.assertEqual(client.get(reverse("sign_in_rules")).status_code, 403)
        self.assertEqual(client.get(reverse("device_policy")).status_code, 403)
        self.assertEqual(self.browser().get(reverse("signed_in_devices")).status_code, 403)

    def test_the_website_uses_the_api_with_its_own_session(self):
        client = self.browser("owner")
        response = client.get("/api/security/summary")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(client.get("/api/security/me").json()["data"]["is_admin"], True)
        self.assertEqual(self.client.get("/api/security/summary").status_code, 401)
