"""How a session ends: signed out, expired, idle, password changed; and coming back."""
import threading
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import TransactionTestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from notification.models import DeviceToken
from security import services
from security.client import Client
from security.models import Device, LoginHistory, SecurityLog, Session, SignInRule
from security.services import MESSAGES

from .base import PASSWORD, Base, Phone, why


class SignOutTests(Base):
    def test_remote_sign_out_is_immediate_and_not_a_ban(self):
        phone = Phone()
        phone.sign_in()
        phone.post("devices/register", {"token": "ExponentPushToken[a]", "platform": "android"})
        self.assertEqual(self.device().push_token, "ExponentPushToken[a]")
        session = self.active().get()
        self.assertEqual(self.data(self.admin().post(
            "security/sessions/revoke", {"session_ids": [session.pk]}))["revoked"], 1)
        self.assertEqual(phone.get("auth/me").status_code, 401)
        refused = phone.renew()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["signed_out"]))
        self.assertFalse(DeviceToken.objects.filter(user=self.asha).exists())
        self.assertEqual(phone.sign_in().status_code, 200)
        self.assertTrue(SecurityLog.objects.filter(action="session_logout",
                                                   performed_by=self.owner).exists())

    def test_remote_sign_out_of_a_browser(self):
        client = self.browser()
        self.assert_in(client)
        self.data(self.admin().post("security/sessions/revoke",
                                    {"session_ids": [self.active().get().pk]}))
        self.assert_out(client)

    def test_signing_out_on_the_phone_and_on_the_website(self):
        phone = Phone()
        phone.sign_in()
        phone.post("auth/logout", {"refresh": phone.refresh})
        client = self.browser()
        self.assert_in(client)
        client.get(reverse("logout"))
        self.assertFalse(self.active().exists())
        self.assertEqual(Session.objects.filter(user=self.asha, session_status="logged_out").count(), 2)

    def test_sign_out_all_of_one_user_and_then_of_everyone(self):
        other = User.objects.create_user("ravi", password=PASSWORD)
        phones = [Phone("phone-1"), Phone("phone-2")]
        for phone in phones:
            phone.sign_in()
        theirs = Phone("phone-9")
        theirs.sign_in("ravi")
        self.data(self.admin().post("security/sessions/revoke-all", {"user_id": self.asha.pk}))
        self.assertEqual([p.get("auth/me").status_code for p in phones], [401, 401])
        self.assertEqual(theirs.get("auth/me").status_code, 200)

        self.data(self.admin().post("security/sessions/revoke-all", {}))
        self.assertEqual(theirs.get("auth/me").status_code, 401)
        self.assertFalse(self.active(other).exists())
        # The one who pressed it stays.
        self.assertEqual(self.admin().get("auth/me").status_code, 200)

    def test_expired_session(self):
        self.policy(session_expiry_hours=1)
        phone = Phone()
        phone.sign_in()
        self.assertEqual(phone.get("auth/me").status_code, 200)
        self.active().update(expires_at=timezone.now() - timedelta(minutes=1))
        response = phone.get("auth/me")
        self.assertEqual((response.status_code, why(response)), (401, MESSAGES["expired"]))
        self.assertEqual(phone.renew().status_code, 403)
        self.assertEqual(Session.objects.get(user=self.asha).session_status, "expired")

    def test_idle_timeout(self):
        self.policy(idle_timeout_minutes=15)
        phone, client = Phone(), self.browser()
        phone.sign_in()
        self.assert_in(client)
        self.active().update(last_activity_at=timezone.now() - timedelta(minutes=16))
        self.assertEqual(phone.get("auth/me").status_code, 401)
        self.assert_out(client)
        self.assertEqual(LoginHistory.objects.filter(user=self.asha, event_type="expired").count(), 2)

    def test_using_it_keeps_it_from_going_idle(self):
        self.policy(idle_timeout_minutes=15)
        phone = Phone()
        phone.sign_in()
        self.active().update(last_activity_at=timezone.now() - timedelta(minutes=14))
        self.assertEqual(phone.get("auth/me").status_code, 200)
        self.assertGreater(self.active().get().last_activity_at, timezone.now() - timedelta(minutes=1))

    def test_sessions_nobody_can_use_are_not_counted_as_active(self):
        phone = Phone()
        phone.sign_in()
        self.active().update(last_activity_at=timezone.now() - timedelta(days=15))
        self.assertEqual(self.data(self.admin().get("security/summary"))["active_sessions"], 1)
        self.assertEqual(Session.objects.get(user=self.asha).session_status, "expired")


class PasswordChangeTests(Base):
    def test_other_sessions_end_when_the_policy_says_so(self):
        self.policy(force_logout_after_password_change=True)
        phone, client = Phone(), self.browser()
        phone.sign_in()
        self.assert_in(client)
        self.asha.refresh_from_db()
        self.asha.set_password("An0ther-pass-2")
        self.asha.save()
        self.assertEqual(phone.get("auth/me").status_code, 401)
        self.assertFalse(self.active().exists())
        self.assertTrue(SecurityLog.objects.filter(action="password_change_logout").exists())

    def test_off_by_default(self):
        phone = Phone()
        phone.sign_in()
        self.asha.refresh_from_db()
        self.asha.set_password("An0ther-pass-2")
        self.asha.save()
        self.assertEqual(phone.get("auth/me").status_code, 200)

    def test_signing_in_again_is_not_a_password_change(self):
        self.policy(force_logout_after_password_change=True)
        first, second = Phone("phone-1"), Phone("phone-2")
        first.sign_in()
        second.sign_in()
        self.assertEqual(first.get("auth/me").status_code, 200)

    def test_an_account_switched_off_loses_its_sessions(self):
        Phone().sign_in()
        self.asha.refresh_from_db()
        self.asha.is_active = False
        self.asha.save()
        self.assertFalse(self.active().exists())

    def test_a_deleted_or_switched_off_account_is_refused_at_renewal(self):
        # A refusal (401), not a server error: the app signs out only when it is refused.
        gone, off = Phone("gone"), Phone("off")
        gone.sign_in()
        User.objects.create_user("ravi", password=PASSWORD)
        off.sign_in("ravi")
        self.asha.delete()
        User.objects.filter(username="ravi").update(is_active=False)
        self.assertEqual(gone.renew().status_code, 401)
        self.assertEqual(off.renew().status_code, 401)


class ComingBackTests(Base):
    def test_a_phone_that_was_out_of_signal_carries_on(self):
        phone = Phone()
        phone.sign_in()
        # Hours later: the access token is long dead, the sign-in is not.
        self.active().update(last_activity_at=timezone.now() - timedelta(hours=20))
        cache.clear()
        phone.access = ""
        self.assertEqual(phone.renew().status_code, 200)
        self.assertEqual(phone.get("auth/me").status_code, 200)
        self.assertEqual(Session.objects.filter(user=self.asha).count(), 1)

    def test_a_signed_out_phone_is_told_when_it_returns(self):
        phone = Phone()
        phone.sign_in()
        services.revoke_sessions(self.active())
        phone.access = ""
        response = phone.renew()
        self.assertEqual((response.status_code, why(response)), (403, MESSAGES["signed_out"]))


class AtOnceTests(TransactionTestCase):
    """Two phones arriving together must not both take the last place or the lock."""

    def together(self, user, clients):
        start = threading.Barrier(len(clients))
        results = []

        def run(client):
            try:
                start.wait(10)
                services.sign_in(user, client)
                results.append("in")
            except services.Refused as refusal:
                results.append(refusal.code)
            finally:
                connection.close()

        threads = [threading.Thread(target=run, args=(c,)) for c in clients]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return sorted(results)

    def test_the_last_free_place(self):
        cache.clear()
        user = User.objects.create_user("asha", password=PASSWORD)
        SignInRule.objects.create(user=user, max_devices=1)
        clients = [Client(channel="android", device_uuid=f"phone-{n}") for n in range(4)]
        self.assertEqual(self.together(user, clients), ["in", "limit", "limit", "limit"])
        self.assertEqual(Device.objects.filter(user=user).count(), 1)

    def test_one_phone_registering_twice_is_one_device(self):
        cache.clear()
        user = User.objects.create_user("asha", password=PASSWORD)
        clients = [Client(channel="android", device_uuid="phone-1") for _ in range(4)]
        self.assertEqual(self.together(user, clients), ["in"] * 4)
        self.assertEqual(Device.objects.filter(user=user).count(), 1)


class LostRenewalTests(Base):
    """The server renews the tokens and its reply never reaches the phone."""

    def setUp(self):
        super().setUp()
        self.phone = Phone()
        self.assertEqual(self.phone.sign_in().status_code, 200)

    def lose_a_reply(self):
        """Renew, and keep what the phone never got. The phone still holds the used token."""
        access, self.phone.access = self.phone.access, ""
        response = self.phone.post("auth/refresh", {"refresh": self.phone.refresh})
        self.phone.access = access
        return self.data(response)

    def test_the_phone_is_answered_again_and_stays_signed_in(self):
        self.lose_a_reply()
        self.assertEqual(self.phone.renew().status_code, 200)
        self.assertEqual(self.phone.get("auth/me").status_code, 200)
        self.assertEqual(self.phone.renew().status_code, 200)
        self.assertEqual(self.active().count(), 1)
        self.assertTrue(SecurityLog.objects.filter(action="renewal_repeated").exists())

    def test_replies_lost_one_after_another(self):
        self.lose_a_reply()
        self.lose_a_reply()
        self.assertEqual(self.phone.renew().status_code, 200)
        self.assertEqual(self.phone.get("auth/me").status_code, 200)

    def test_the_pair_that_went_missing_no_longer_works(self):
        missing = self.lose_a_reply()
        self.assertEqual(self.phone.renew().status_code, 200)
        other = Phone()
        other.access, other.refresh = missing["access"], missing["refresh"]
        self.assertEqual(other.get("auth/me").status_code, 401)
        self.assertEqual(other.renew().status_code, 403)

    def test_a_used_token_is_refused_once_the_new_pair_has_been_used(self):
        used = self.phone.refresh
        self.assertEqual(self.phone.renew().status_code, 200)
        self.assertEqual(self.phone.get("auth/me").status_code, 200)
        self.phone.refresh, self.phone.access = used, ""
        self.assertEqual(self.phone.renew().status_code, 401)

    def test_a_used_token_is_refused_once_the_new_one_has_been_exchanged(self):
        used = self.phone.refresh
        self.assertEqual(self.phone.renew().status_code, 200)
        self.assertEqual(self.phone.renew().status_code, 200)
        self.phone.refresh, self.phone.access = used, ""
        self.assertEqual(self.phone.renew().status_code, 401)

    def test_another_phone_is_not_answered(self):
        self.lose_a_reply()
        thief = Phone("phone-2")
        thief.refresh = self.phone.refresh
        self.assertEqual(thief.renew().status_code, 401)
        nameless = Phone("")
        nameless.refresh = self.phone.refresh
        self.assertEqual(nameless.renew().status_code, 401)

    def test_a_session_signed_out_from_the_office_stays_out(self):
        self.lose_a_reply()
        self.data(self.admin().post("security/sessions/revoke",
                                    {"session_ids": [self.active().exclude(user=self.owner).get().pk]}))
        refused = self.phone.renew()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["signed_out"]))

    def test_the_first_renewal_after_the_module_arrived(self):
        self.phone.refresh, self.phone.access = str(RefreshToken.for_user(self.asha)), ""
        self.lose_a_reply()
        self.assertEqual(self.phone.renew().status_code, 200)
        self.assertEqual(self.phone.get("auth/me").status_code, 200)


class ShutOutReasonTests(Base):
    def test_a_blocked_phone_is_told_it_is_blocked(self):
        phone = Phone()
        phone.sign_in()
        self.data(self.admin().post("security/devices/block", {"device_id": self.device().pk}))
        answer = phone.get("auth/me")
        self.assertEqual((answer.status_code, why(answer)), (401, MESSAGES["blocked"]))
        refused = phone.renew()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["blocked"]))

    def test_a_revoked_phone_is_told_its_access_was_removed(self):
        phone = Phone()
        phone.sign_in()
        self.data(self.admin().post("security/devices/revoke", {"device_id": self.device().pk}))
        refused = phone.renew()
        # Re-registration is on unless policy turns it off: told to ask again.
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["revoked_retry"]))
        self.policy(allow_device_reregistration=False)
        refused = phone.renew()
        self.assertEqual((refused.status_code, why(refused)), (403, MESSAGES["revoked"]))

    def test_the_phone_being_used_is_marked(self):
        phone = Phone()
        phone.sign_in()
        self.admin()
        rows = self.data(self.admin().get("security/devices"))["rows"]
        self.assertEqual({row["username"]: row["current"] for row in rows},
                         {"owner": True, "asha": False})
        mine = self.data(phone.get("security/mine"))["devices"]
        self.assertEqual([row["current"] for row in mine], [True])
