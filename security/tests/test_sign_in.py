"""Signing in: the ordinary cases, new devices, approval, blocking, rules and limits."""
from datetime import timedelta
from unittest import mock

from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from notification.models import DeviceToken
from security.models import ApprovalRequest, LoginHistory, Session, SignInRule
from security.services import MESSAGES

from .base import PASSWORD, Base, Phone, why


class OrdinarySignInTests(Base):
    def test_web_sign_in(self):
        client = self.browser()
        self.assert_in(client)
        self.assert_in(client)
        session = self.active().get()
        self.assertEqual((session.login_type, session.device.device_model), ("web", "Chrome"))
        self.assertIn("bims_browser", client.cookies)
        self.assertEqual(LoginHistory.objects.filter(user=self.asha, event_type="login").count(), 1)

    def test_android_sign_in_registers_the_phone_once(self):
        phone = Phone()
        self.assertEqual(phone.sign_in().status_code, 200)
        self.assertEqual(phone.sign_in().status_code, 200)
        device = self.device()
        self.assertEqual(
            (device.device_name, device.device_model, device.os_version, device.app_version,
             device.platform, device.device_status),
            ("samsung SM-F127G", "SM-F127G", "13", "0.3.5", "android", "approved"))
        session = self.active().first()
        self.assertEqual(len(session.session_token_hash), 64)
        secret = RefreshToken(phone.refresh)["sid"]
        self.assertNotIn(secret, session.session_token_hash)
        self.assertEqual(phone.get("auth/me").status_code, 200)

    def test_an_older_app_without_an_id_still_signs_in(self):
        phone = Phone(phone_id="")
        self.assertEqual(phone.sign_in().status_code, 200)
        self.assertEqual(phone.renew().status_code, 200)

    def test_tokens_from_before_the_module_are_given_a_session(self):
        phone = Phone()
        phone.refresh = str(RefreshToken.for_user(self.asha))
        self.assertEqual(phone.renew().status_code, 200)
        self.assertEqual(self.active().count(), 1)
        self.assertTrue(RefreshToken(phone.refresh)["sid"])

    def test_a_wrong_password_is_recorded(self):
        phone = Phone()
        self.assertEqual(phone.sign_in(password="nope").status_code, 401)
        self.assertEqual(LoginHistory.objects.get(event_type="failed").username, "asha")
        self.assertFalse(Session.objects.exists())


class UpdatedAppTests(Base):
    """Signed in on the old app, which sends no ID, then updated without signing out."""

    def updated(self, old, phone_id="phone-1"):
        phone = Phone(phone_id)
        phone.access, phone.refresh = old.access, old.refresh
        return phone

    def old_app(self):
        old = Phone(phone_id="")
        self.assertEqual(old.sign_in().status_code, 200)
        self.assertIsNone(self.active().get().device)
        return old

    def test_the_phone_is_registered_at_its_next_request(self):
        phone = self.updated(self.old_app())
        self.assertEqual(phone.get("auth/me").status_code, 200)
        self.assertEqual(phone.renew().status_code, 200)
        self.assertEqual(self.active().get().device, self.device())
        self.assertEqual(self.device().app_version, "0.3.5")

    def test_it_takes_a_waiting_lock_without_losing_the_session(self):
        old = self.old_app()
        self.rule(lock_to_one_phone=True)
        phone = self.updated(old)
        self.assertEqual(phone.get("auth/me").status_code, 200)
        self.assertEqual(SignInRule.objects.get().locked_device, self.device())
        self.assertEqual(phone.renew().status_code, 200)

    def test_it_is_refused_when_it_may_not_be_registered(self):
        old = self.old_app()
        self.policy(require_admin_approval=True)
        phone = self.updated(old)
        response = phone.get("auth/me")
        self.assertEqual((response.status_code, why(response)), (401, MESSAGES["pending"]))
        self.assertEqual(self.device().device_status, "pending")
        self.assertFalse(self.active().exists())


class ApprovalTests(Base):
    def test_a_new_phone_waits_and_is_let_in_once_approved(self):
        self.policy(require_admin_approval=True)
        phone = Phone()
        refused = phone.sign_in()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["pending"]))
        self.assertEqual(self.device().device_status, "pending")
        self.assertEqual(phone.sign_in().status_code, 403)
        self.assertEqual(ApprovalRequest.objects.filter(request_status="pending").count(), 1)
        self.assertFalse(self.active().exists())

        self.data(self.decide("approve", self.device()))
        self.assertEqual(ApprovalRequest.objects.get().request_status, "approved")
        self.assertEqual(phone.sign_in().status_code, 200)

    def test_rejected(self):
        self.rule(require_approval=True)
        Phone().sign_in()
        self.data(self.decide("reject", self.device(), reason="Personal phone"))
        self.assertEqual(ApprovalRequest.objects.get().rejection_reason, "Personal phone")
        self.assertEqual(self.device().device_status, "rejected")

    def test_blocked_stays_out_after_reinstalling(self):
        phone = Phone()
        phone.sign_in()
        phone.post("devices/register", {"token": "ExponentPushToken[a]", "platform": "android"})
        self.data(self.decide("block", self.device()))
        self.assertEqual(phone.get("auth/me").status_code, 401)
        self.assertFalse(DeviceToken.objects.filter(user=self.asha).exists())
        # A reinstall keeps Android's ID, so it is the same device.
        again = Phone().sign_in()
        self.assertEqual((again.status_code, why(again)), (403, MESSAGES["blocked"]))
        self.data(self.decide("approve", self.device()))
        self.assertEqual(Phone().sign_in().status_code, 200)

    def test_a_revoked_phone_may_only_ask_again(self):
        Phone().sign_in()
        self.data(self.decide("revoke", self.device()))
        again = Phone().sign_in()
        self.assertEqual((again.status_code, why(again)), (403, MESSAGES["pending"]))
        self.data(self.decide("approve", self.device()))
        self.assertEqual(Phone().sign_in().status_code, 200)

    def test_re_registration_can_be_switched_off(self):
        self.policy(allow_device_reregistration=False)
        Phone().sign_in()
        self.data(self.decide("revoke", self.device()))
        again = Phone().sign_in()
        self.assertEqual((again.status_code, why(again)), (403, MESSAGES["revoked"]))
        self.assertEqual(self.device().device_status, "revoked")

    def test_trusted_devices_only(self):
        first = Phone()
        first.sign_in()
        self.policy(require_trusted_device=True)
        self.assertEqual(first.get("auth/me").status_code, 401)
        refused = Phone().sign_in()
        self.assertEqual(why(refused), MESSAGES["untrusted"])
        self.data(self.decide("trust", self.device()))
        self.assertEqual(Phone().sign_in().status_code, 200)

    def test_an_app_too_old_to_name_its_phone_can_be_refused(self):
        self.policy(require_device_registration=True)
        refused = Phone(phone_id="").sign_in()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["update_app"]))


class RuleTests(Base):
    def test_one_phone_only(self):
        self.rule(lock_to_one_phone=True)
        self.assertEqual(Phone("phone-1").sign_in().status_code, 200)
        self.assertEqual(SignInRule.objects.get().locked_device, self.device())
        other = Phone("phone-2").sign_in()
        self.assertEqual((other.status_code, why(other)), (403, MESSAGES["locked"]))
        self.assertEqual(Phone("phone-1").sign_in().status_code, 200)

    def test_switching_the_lock_to_a_chosen_phone_cuts_the_other_off(self):
        first, second = Phone("phone-1"), Phone("phone-2")
        first.sign_in()
        second.sign_in()
        self.rule(lock_to_one_phone=True, locked_device_id=self.device("phone-2").pk)
        self.assertEqual(first.get("auth/me").status_code, 401)
        self.assertEqual(second.get("auth/me").status_code, 200)

    def test_releasing_the_lock(self):
        self.rule(lock_to_one_phone=True)
        old, new = Phone("phone-1"), Phone("phone-2")
        old.sign_in()
        self.rule(release=True)
        self.assertEqual(old.renew().status_code, 403)
        self.assertEqual(new.sign_in().status_code, 200)
        self.assertEqual(SignInRule.objects.get().locked_device, self.device("phone-2"))

    def test_app_only_blocks_the_browser(self):
        client = self.browser()
        self.assert_in(client)
        self.rule(app_only=True)
        self.assert_out(client)
        self.assert_out(self.browser())
        self.assertEqual(Phone().sign_in().status_code, 200)

    def test_web_only_blocks_the_phone(self):
        phone = Phone()
        phone.sign_in()
        self.rule(web_only=True)
        self.assertEqual(phone.get("auth/me").status_code, 401)
        refused = Phone().sign_in()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["web_only"]))
        self.assert_in(self.browser())

    def test_app_only_and_web_only_cannot_both_be_set(self):
        response = self.admin().put(f"security/signin-rules/{self.asha.pk}",
                                    {"app_only": True, "web_only": True})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(SignInRule.objects.exists())
        self.rule(app_only=True)
        response = self.admin().put(f"security/signin-rules/{self.asha.pk}", {"web_only": True})
        self.assertEqual(response.status_code, 400)

    def test_the_most_phones_allowed(self):
        self.rule(max_devices=2)
        self.assertEqual(Phone("phone-1").sign_in().status_code, 200)
        self.assertEqual(Phone("phone-2").sign_in().status_code, 200)
        third = Phone("phone-3").sign_in()
        self.assertEqual((third.status_code, why(third)), (403, MESSAGES["limit"]))
        self.data(self.decide("revoke", self.device("phone-1")))
        self.assertEqual(Phone("phone-3").sign_in().status_code, 200)
        # Approving a fourth over the limit is refused too.
        self.assertEqual(self.decide("approve", self.device("phone-1")).status_code, 400)

    def test_the_default_limit_and_a_rule_of_no_limit(self):
        self.policy(default_max_devices=1)
        Phone("phone-1").sign_in()
        self.assertEqual(Phone("phone-2").sign_in().status_code, 403)
        self.rule(max_devices=0)
        self.assertEqual(Phone("phone-2").sign_in().status_code, 200)

    def test_a_disabled_rule_limits_nothing(self):
        self.rule(max_devices=1, is_enabled=False)
        self.assertEqual(Phone("phone-1").sign_in().status_code, 200)
        self.assertEqual(Phone("phone-2").sign_in().status_code, 200)

    def test_minimum_app_version(self):
        phone = Phone(version="0.3.5")
        phone.sign_in()
        self.policy(min_app_version="0.4.0")
        self.assertEqual(phone.get("auth/me").status_code, 401)
        refused = Phone(version="0.3.9").sign_in()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["update_app"]))
        self.assertEqual(Phone(version="0.4.0").sign_in().status_code, 200)

    def test_a_channel_switched_off(self):
        self.policy(enable_web_login=False)
        self.assert_out(self.browser())
        # ...but not for an administrator, or nobody could switch it back on.
        self.assert_in(self.browser("owner"))
        self.policy(enable_web_login=True, enable_android_login=False)
        self.assertEqual(why(Phone().sign_in()), MESSAGES["app_off"])

    def test_without_the_override_administrators_are_held_to_the_rules(self):
        self.policy(allow_admin_override=False, default_max_devices=1)
        refused = Phone("second-admin-phone").sign_in("owner")
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["limit"]))

    def test_settings_that_would_shut_everyone_out_are_refused(self):
        for values in ({"enable_web_login": False, "enable_android_login": False},
                       {"allow_admin_override": False, "require_trusted_device": True},
                       {"min_app_version": "latest"}, {"idle_timeout_minutes": -1},
                       {"no_such_setting": True}):
            response = self.admin().put("security/policies", {"values": values})
            self.assertEqual(response.status_code, 400, values)


class PageFromTheAppTests(Base):
    """A website page opened inside the app belongs to the phone's session."""

    def setUp(self):
        super().setUp()
        self.asha.is_superuser = True
        self.asha.save(update_fields=["is_superuser"])

    def link(self, phone):
        return self.data(phone.get("mobile-report-link?report=ledger_report"))["url"]

    def test_it_is_part_of_the_phone_and_ends_with_it(self):
        SignInRule.objects.create(user=self.asha, app_only=True)
        phone = Phone()
        phone.sign_in()
        url = self.link(phone)
        view = self.client_class()
        view.get(url)
        self.assertEqual(view.session["security_session"], self.active().get().pk)
        self.assert_in(view)
        self.assertEqual(Session.objects.filter(user=self.asha).count(), 1)
        cache.clear()
        self.data(self.admin().post("security/sessions/revoke",
                                    {"session_ids": [self.active().get().pk]}))
        self.assert_out(view)
        # ...and the link itself no longer signs anybody in.
        fresh = self.client_class()
        fresh.get(url)
        self.assertNotIn("_auth_user_id", fresh.session)

    def test_viewing_as_someone_is_not_their_device(self):
        client = self.client_class()
        client.force_login(self.asha)
        session = client.session
        session["impersonator_id"] = self.owner.pk
        session.save()
        client.get(reverse("my_devices"))
        self.assertFalse(Session.objects.filter(user=self.asha).exists())
