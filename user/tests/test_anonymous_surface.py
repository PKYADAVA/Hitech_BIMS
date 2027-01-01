"""What a visitor who is not signed in can reach.

The ERP is on the open internet, so the list of addresses that answer a signed-out
visitor has to be a list somebody chose. ``user_analytics_data`` once answered them
all with every user's username, email and last login because the page around it had
a sign-in requirement and the data view behind it did not, and nothing else looked.

:class:`EveryAddressTests` asks for every address that needs no argument and fails on
any answer other than a redirect, a refusal or a missing page, unless the address is
on the list below. A new view that forgets its guard therefore fails here, rather
than in production.
"""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import get_resolver
from django.urls.resolvers import URLPattern, URLResolver

#: Addresses that answer a signed-out visitor on purpose, and why.
OPEN_ON_PURPOSE = {
    "/login/": "the sign-in page",
    "/forgot-password/": "the page linked from it",
    "/admin/login/": "the Django admin's own sign-in page",
    "/app/": "the install page for the phone app",
    "/api/v1/app-version": "the phone asks which version is current before it signs in",
    "/api/v1/health": "the hosting platform's liveness probe",
    "/api/v1/ready": "the hosting platform's readiness probe",
    "/api/v1/docs": "API documentation (worth restricting to staff: see the review)",
    "/api/v1/schema": "API schema (worth restricting to staff: see the review)",
    "/data-backup/status/": "polled by every page's notice without cookies, on purpose; says "
                            "only whether entries are paused (see databackup.views.status)",
}


def _plain_addresses():
    """Every route in the URL configuration that takes no argument."""
    found = set()

    def walk(patterns, prefix=""):
        for p in patterns:
            route = prefix + str(p.pattern)
            if isinstance(p, URLResolver):
                walk(p.url_patterns, route)
            elif isinstance(p, URLPattern):
                if any(ch in route for ch in "<^$()?\\"):
                    continue
                found.add("/" + route)

    walk(get_resolver().url_patterns)
    return sorted(found)


@override_settings(SECURE_SSL_REDIRECT=False)
class EveryAddressTests(TestCase):
    def test_nothing_answers_a_signed_out_visitor_except_what_is_listed(self):
        client = Client(raise_request_exception=False)
        answered = {}
        for path in _plain_addresses():
            if path.startswith(("/media", "/static")):
                continue
            response = client.get(path)
            # A redirect (to sign in, or anywhere else), a refusal, a missing page or a
            # wrong method carries no data. An answer or a crash is what matters: a crash
            # means the code ran for somebody who is not signed in.
            if response.status_code == 200 or response.status_code >= 500:
                answered[path] = response.status_code
        unexpected = {p: s for p, s in answered.items() if p not in OPEN_ON_PURPOSE}
        self.assertEqual(
            unexpected, {},
            "These addresses answered a visitor who is not signed in. Put @login_required "
            "(or the class's equivalent) on them, or list them in OPEN_ON_PURPOSE with the reason.")


class NamedViewsTests(TestCase):
    """The views this was written for, by name, so a failure says which."""

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "analytics_viewer", "viewer@example.com", "Str0ngPass!")

    def test_analytics_data_sends_a_signed_out_visitor_to_sign_in(self):
        response = Client().get("/analytics/data/")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login/", response["Location"])
        self.assertNotIn(b"analytics_viewer", response.content)
        self.assertNotIn(b"viewer@example.com", response.content)

    def test_analytics_data_still_answers_a_signed_in_user(self):
        client = Client()
        client.force_login(self.user)
        response = client.get("/analytics/data/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("users", response.json())

    def test_the_two_hr_pages_send_a_signed_out_visitor_to_sign_in(self):
        for path in ("/employee-group/", "/employee/attendance/list/"):
            with self.subTest(path=path):
                response = Client().get(path)
                self.assertEqual(response.status_code, 302)
                self.assertIn("/login/", response["Location"])
