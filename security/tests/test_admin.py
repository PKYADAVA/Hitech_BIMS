"""The admin site still opens with this app's dotted permission codes installed."""
from django.contrib.auth.models import Permission, User
from django.test import TestCase


class AdminPageTests(TestCase):
    def test_superuser_can_open_the_admin_home(self):
        self.assertTrue(Permission.objects.filter(codename="devices.view").exists())
        self.client.force_login(User.objects.create_superuser("root", password="x"))
        self.assertEqual(self.client.get("/admin/").status_code, 200)
