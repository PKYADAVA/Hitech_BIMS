"""Send Notification must let the signed-in user address themselves, employee record or not."""
from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from alerthub.forms import ManualNotificationForm
from alerthub.models import NotificationRecipient, OutgoingNotification
from hr.models import Employee
from notification.models import DeviceToken


class SendToSelfTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("owner", "o@x.com", "Str0ngPass!",
                                                   first_name="Asha", last_name="Rao")
        staff = User.objects.create_user("field", "f@x.com", "Str0ngPass!")
        Employee.objects.create(full_name="Field Person", user=staff)
        DeviceToken.objects.create(user=self.owner, token="ExponentPushToken[x]", platform="android")
        self.client.force_login(self.owner)

    def offered(self):
        response = self.client.get(reverse("alerthub:send_notification_recipients"), {"users": self.owner.pk})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_the_list_offers_the_signed_in_user_first(self):
        data = self.offered()
        first = data["employees"][0]
        self.assertEqual((first["id"], first["name"], first["you"]), (self.owner.pk, "Asha Rao (you)", True))
        self.assertEqual(len(data["employees"]), 2)
        self.assertEqual(data["preview"]["push_capable"], 1)

    def test_an_employee_is_not_listed_twice(self):
        Employee.objects.create(full_name="Asha Rao", user=self.owner)
        ids = [row["id"] for row in self.offered()["employees"]]
        self.assertEqual(ids.count(self.owner.pk), 1)

    def test_a_notification_to_oneself_is_sent(self):
        response = self.client.post(reverse("alerthub:send_notification"), {
            "notification_type": OutgoingNotification._meta.get_field("notification_type").choices[0][0],
            "title": "Test", "message": "Testing my phone",
            "priority": OutgoingNotification._meta.get_field("priority").choices[0][0],
            "category": OutgoingNotification._meta.get_field("category").choices[0][0],
            "users": [self.owner.pk], "schedule": "now", "action": "send",
        })
        self.assertEqual(response.status_code, 302, getattr(response, "context", None) and
                         response.context["form"].errors)
        self.assertEqual(NotificationRecipient.objects.filter(user=self.owner).count(), 1)

    def test_a_limited_sender_may_still_address_themselves(self):
        limited = User.objects.create_user("limited", "l@x.com", "Str0ngPass!")
        form = ManualNotificationForm(user=limited)
        form.cleaned_data = {"users": [limited]}
        self.assertEqual(form.clean_users(), [limited])
