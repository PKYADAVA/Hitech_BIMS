"""A phone, a browser and an administrator, as the tests need them."""
from django.contrib.auth.models import Group, Permission, User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from security.models import Device, Session

PASSWORD = "Str0ng-pass-1"
CHROME = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
          "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


class Phone:
    """An installed app: it sends who it is with every request, and keeps its tokens."""

    def __init__(self, phone_id="phone-1", name="samsung SM-F127G", version="0.3.5", platform="android"):
        self.phone_id = phone_id
        self.headers = {}
        if phone_id:
            self.headers = {
                "HTTP_X_PHONE_ID": phone_id, "HTTP_X_PHONE_NAME": name,
                "HTTP_X_PHONE_MODEL": "SM-F127G", "HTTP_X_OS_VERSION": "13",
                "HTTP_X_PHONE_OS": platform, "HTTP_X_APP_VERSION": version,
            }
        self.api = APIClient()
        self.access = self.refresh = ""

    def _extra(self):
        extra = dict(self.headers)
        if self.access:
            extra["HTTP_AUTHORIZATION"] = f"Bearer {self.access}"
        return extra

    def post(self, path, body=None):
        cache.clear()  # the sign-in rate limit is not what is under test
        return self.api.post(f"/api/v1/{path}", body or {}, format="json", **self._extra())

    def put(self, path, body):
        return self.api.put(f"/api/v1/{path}", body, format="json", **self._extra())

    def get(self, path):
        return self.api.get(f"/api/v1/{path}", **self._extra())

    def _keep(self, response):
        if response.status_code == 200:
            data = response.json()["data"]
            self.access, self.refresh = data["access"], data.get("refresh", self.refresh)
        return response

    def sign_in(self, username="asha", password=PASSWORD):
        self.access = ""
        return self._keep(self.post("auth/login", {"username": username, "password": password}))

    def renew(self):
        access, self.access = self.access, ""
        response = self._keep(self.post("auth/refresh", {"refresh": self.refresh}))
        self.access = self.access or access
        return response


def why(response):
    return response.json()["error"]["message"]


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = User.objects.create_superuser("owner", "o@example.com", PASSWORD)
        self.asha = User.objects.create_user("asha", password=PASSWORD)

    # -- the website

    def browser(self, username="asha", password=PASSWORD):
        """A browser that has typed the password; nothing else asked for yet."""
        cache.clear()
        client = self.client_class(HTTP_USER_AGENT=CHROME)
        client.post(reverse("login"), {"username": username, "password": password, "remember": "on"})
        return client

    def open_page(self, client):
        return client.get(reverse("my_devices"))

    def assert_in(self, client):
        self.assertEqual(self.open_page(client).status_code, 200)

    def assert_out(self, client):
        response = self.open_page(client)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.assertNotIn("_auth_user_id", client.session)

    # -- the administrator, from a phone of their own

    def admin(self):
        if not hasattr(self, "_admin"):
            self._admin = Phone("admin-phone")
            self.assertEqual(self._admin.sign_in("owner").status_code, 200)
        return self._admin

    def data(self, response, status=200):
        self.assertEqual(response.status_code, status, response.content)
        return response.json()["data"]

    def policy(self, **values):
        return self.data(self.admin().put("security/policies", {"values": values}))

    def rule(self, user=None, **values):
        return self.data(self.admin().put(f"security/signin-rules/{(user or self.asha).pk}", values))

    def decide(self, action, device, **extra):
        return self.admin().post(f"security/devices/{action}", {"device_id": device.pk, **extra})

    # -- records

    def device(self, phone_id="phone-1", user=None):
        return Device.objects.get(user=user or self.asha, device_uuid=phone_id)

    def active(self, user=None):
        return Session.objects.filter(user=user or self.asha, session_status=Session.Status.ACTIVE)

    def staff(self, username, *codes, group=None):
        """A user whose role holds ``codes`` of the module's permissions."""
        user = User.objects.create_user(username, password=PASSWORD)
        role = Group.objects.create(name=group or username)
        role.permissions.add(*Permission.objects.filter(
            content_type__app_label="security", codename__in=codes))
        user.groups.add(role)
        return user
