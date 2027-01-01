"""The website's password forms refuse the next try after too many failures."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from security.models import Channel, LoginHistory

User = get_user_model()
PASSWORD = "Str0ngPass!"


def wrong(client, username="guarded", path="/login/", ip="10.0.0.1"):
    return client.post(path, {"username": username, "password": "not-it"}, REMOTE_ADDR=ip)


def fail_rows(n, username="guarded", ip="10.0.0.1", channel=Channel.WEB, minutes_ago=0):
    when = timezone.now() - timedelta(minutes=minutes_ago)
    for _ in range(n):
        LoginHistory.objects.create(username=username, login_type=channel, event_type="failed",
                                    ip_address=ip, event_time=when)


@override_settings(SECURE_SSL_REDIRECT=False)
class LoginGuardTests(TestCase):
    def setUp(self):
        User.objects.create_user("guarded", "g@example.com", PASSWORD)
        User.objects.create_user("bystander", "b@example.com", PASSWORD)
        self.client = Client()

    def test_five_wrong_tries_then_the_sixth_is_refused_even_with_the_right_password(self):
        for _ in range(5):
            self.assertEqual(wrong(self.client).status_code, 200)
        refused = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                                   REMOTE_ADDR="10.0.0.1")
        self.assertEqual(refused.status_code, 429)
        self.assertIn(b"Too many failed sign-in attempts", refused.content)
        self.assertEqual(refused["Retry-After"], "900")
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_the_refusal_keeps_what_was_typed_and_is_not_a_crash(self):
        fail_rows(5)
        response = self.client.post("/login/", {"username": "guarded", "password": "x"},
                                    REMOTE_ADDR="10.0.0.1")
        self.assertEqual(response.status_code, 429)
        self.assertIn(b"guarded", response.content)

    def test_four_wrong_tries_and_then_the_right_password_still_signs_in(self):
        for _ in range(4):
            wrong(self.client)
        ok = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                              REMOTE_ADDR="10.0.0.1")
        self.assertEqual(ok.status_code, 302)

    def test_another_username_from_the_same_address_is_not_held_up(self):
        fail_rows(5)
        ok = self.client.post("/login/", {"username": "bystander", "password": PASSWORD},
                              REMOTE_ADDR="10.0.0.1")
        self.assertEqual(ok.status_code, 302)

    def test_the_same_username_from_a_quiet_address_is_not_held_up(self):
        fail_rows(5, ip="10.0.0.1")
        ok = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                              REMOTE_ADDR="10.0.0.99")
        self.assertEqual(ok.status_code, 302)

    def test_changing_address_every_try_is_still_capped_per_username(self):
        for i in range(15):
            fail_rows(1, ip=f"10.0.1.{i}")
        refused = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                                   REMOTE_ADDR="10.0.9.9")
        self.assertEqual(refused.status_code, 429)

    def test_upper_case_does_not_get_round_the_count(self):
        fail_rows(5, username="GUARDED")
        self.assertEqual(wrong(self.client, username="guarded").status_code, 429)

    def test_failures_older_than_the_window_do_not_count(self):
        fail_rows(20, minutes_ago=16)
        ok = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                              REMOTE_ADDR="10.0.0.1")
        self.assertEqual(ok.status_code, 302)

    def test_failures_on_the_phone_do_not_lock_the_website(self):
        fail_rows(30, channel=Channel.ANDROID)
        ok = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                              REMOTE_ADDR="10.0.0.1")
        self.assertEqual(ok.status_code, 302)

    def test_the_admin_sign_in_is_guarded_too(self):
        fail_rows(5)
        response = wrong(self.client, path="/admin/login/")
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response["Retry-After"], "900")

    def test_looking_at_the_form_is_never_refused(self):
        fail_rows(50)
        self.assertEqual(self.client.get("/login/", REMOTE_ADDR="10.0.0.1").status_code, 200)

    @override_settings(LOGIN_GUARD_ENABLED=False)
    def test_it_can_be_switched_off(self):
        fail_rows(50)
        ok = self.client.post("/login/", {"username": "guarded", "password": PASSWORD},
                              REMOTE_ADDR="10.0.0.1")
        self.assertEqual(ok.status_code, 302)

    @override_settings(LOGIN_GUARD_PER_IP=2)
    def test_the_limit_is_a_setting(self):
        wrong(self.client)
        wrong(self.client)
        self.assertEqual(wrong(self.client).status_code, 429)


@override_settings(SECURE_SSL_REDIRECT=False)
class SignedOutCrashTests(TestCase):
    """Things a bot sends that used to be a 500."""

    def test_a_login_post_without_fields_is_a_failed_sign_in_not_a_server_error(self):
        response = Client(raise_request_exception=False).post("/login/", {})
        self.assertEqual(response.status_code, 200)

    def test_the_toggles_send_a_signed_out_visitor_to_sign_in(self):
        for path in ("/ui-settings/toggle-theme/", "/ui-settings/toggle-nav-layout/"):
            for method in ("get", "post"):
                with self.subTest(path=path, method=method):
                    response = getattr(Client(raise_request_exception=False), method)(path)
                    self.assertEqual(response.status_code, 302)
                    self.assertIn("/login/", response["Location"])
