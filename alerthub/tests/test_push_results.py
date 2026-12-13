"""Who a push reached, where an alert leads, and what stops it arriving."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from alerthub.dispatch import dispatch
from alerthub.models import Notification, OutgoingNotification
from alerthub.push import check_receipts, send_alert_push
from alerthub.serializers import NotificationSerializer, page_tab
from notification.models import DeviceToken


def accepted(*tokens, dead=()):
    """What send_push answers when Expo takes these and calls the ``dead`` ones gone."""
    return {"sent": len(tokens), "ids": {f"ticket-{t}": t for t in tokens},
            "dead": list(dead), "refused": [],
            **({"error": "DeviceNotRegistered"} if dead else {})}


class PushResultTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_superuser("owner", "o@example.com", "x")
        self.asha = User.objects.create_user("asha", password="x")
        self.ravi = User.objects.create_user("ravi", password="x")
        DeviceToken.objects.create(user=self.asha, token="a", platform="android")
        DeviceToken.objects.create(user=self.ravi, token="r", platform="android")
        self.alert = Notification.objects.create(
            rule_key="t", module="broiler", title="T", message="M", metadata={"days": 2},
            action_url=reverse("daily_entry_list"))

    def report(self):
        self.alert.refresh_from_db()
        return self.alert.metadata["push"]

    def push(self, result):
        with mock.patch("notification.push.send_push", return_value=result):
            return send_alert_push(self.alert, [self.asha, self.ravi])

    def test_the_result_is_kept_per_person_and_dead_phones_are_forgotten(self):
        self.assertEqual(self.push(accepted("a", dead=["r"])), 1)
        report = self.report()
        self.assertEqual(report["users"], {str(self.asha.pk): "sent", str(self.ravi.pk): "failed"})
        self.assertEqual((report["phones"], report["accepted"]), (2, 1))
        self.assertEqual(self.alert.metadata["days"], 2)
        self.assertEqual(list(DeviceToken.objects.values_list("token", flat=True)), ["a"])

    def test_receipts_say_who_it_was_delivered_to(self):
        self.push(accepted("a", "r"))
        with mock.patch("notification.push.get_receipts",
                        return_value={"ticket-a": "", "ticket-r": "DeviceNotRegistered"}):
            self.assertEqual(check_receipts(), 2)
        report = self.report()
        self.assertEqual(report["users"], {str(self.asha.pk): "delivered", str(self.ravi.pk): "failed"})
        self.assertEqual(report["delivered"], 1)
        self.assertNotIn("pending", report)
        self.assertEqual(list(DeviceToken.objects.values_list("token", flat=True)), ["a"])

    def test_an_answer_not_ready_yet_is_asked_about_again(self):
        self.push(accepted("a", "r"))
        with mock.patch("notification.push.get_receipts", return_value={"ticket-a": ""}):
            check_receipts()
        self.assertEqual(list(self.report()["pending"]), ["ticket-r"])

    def test_either_of_two_phones_is_enough(self):
        DeviceToken.objects.create(user=self.asha, token="a2", platform="android")
        self.push(accepted("a", "a2", "r"))
        for receipts, state in (({"ticket-a": "MessageTooBig"}, "sent"),
                                ({"ticket-a2": ""}, "delivered")):
            with mock.patch("notification.push.get_receipts", return_value=receipts):
                check_receipts()
            self.assertEqual(self.report()["users"][str(self.asha.pk)], state)

    def test_readers_of_an_alert_are_not_shown_the_delivery_record(self):
        self.push(accepted("a", "r"))
        self.alert.refresh_from_db()
        data = NotificationSerializer(self.alert, context={}).data
        self.assertEqual(data["metadata"], {"days": 2})
        self.assertEqual(data["tab"], "daily_entry_list")

    def test_an_alert_that_links_nowhere_has_no_tab(self):
        self.assertEqual((page_tab(""), page_tab("/no-such-page/")), ("", ""))
        self.assertEqual(page_tab(reverse("broiler_batch_list") + "?batch=1"), "broiler_batch")

    def test_the_sender_sees_who_it_reached(self):
        outgoing = OutgoingNotification.objects.create(
            title="Hello", message="There", created_by=self.owner)
        outgoing.users.set([self.asha, self.ravi])
        with mock.patch("notification.push.send_push", return_value=accepted("a", "r")), \
                self.captureOnCommitCallbacks(execute=True):
            dispatch(outgoing)
        self.client.force_login(self.owner)
        with mock.patch("notification.push.get_receipts",
                        return_value={"ticket-a": "", "ticket-r": "InvalidCredentials"}):
            page = self.client.get(reverse("alerthub:outgoing_detail", args=[outgoing.pk]))
        self.assertContains(page, "Delivered to phone")
        self.assertContains(page, "Not delivered")
        self.assertContains(page, "InvalidCredentials")


class SignOutTests(TestCase):
    def test_signing_out_stops_pushes_to_that_phone_only(self):
        asha = User.objects.create_user("asha", password="x")
        ravi = User.objects.create_user("ravi", password="x")
        DeviceToken.objects.create(user=asha, token="phone")
        DeviceToken.objects.create(user=asha, token="tablet")
        DeviceToken.objects.create(user=ravi, token="other")
        api = APIClient()
        api.force_authenticate(asha)
        for token in ("phone", "other"):          # nobody can drop another person's phone
            api.post("/api/v1/auth/logout",
                     {"refresh": str(RefreshToken.for_user(asha)), "push_token": token}, format="json")
        self.assertEqual(sorted(DeviceToken.objects.values_list("token", flat=True)),
                         ["other", "tablet"])


@override_settings(ALERT_SCAN_TOKEN="secret")
class ScheduledSendTests(TestCase):
    def scheduled(self, ago):
        row = OutgoingNotification.objects.create(
            title="Hello", message="There", status=OutgoingNotification.SCHEDULED,
            send_at=timezone.now() - ago)
        row.users.set([self.user])
        return row

    def test_a_timer_that_will_not_wait_is_answered_before_the_work(self):
        post = lambda: self.client.post("/tasks/alert-scan/?background=1", HTTP_X_ALERT_SCAN_TOKEN="secret")
        with mock.patch("alerthub.trigger.threading.Thread") as thread:
            first, second = post(), post()
        self.assertEqual((first.status_code, first.json()["started"]), (202, True))
        self.assertEqual(second.json()["started"], False)     # one at a time
        self.assertEqual(thread.call_count, 1)
        # Run what the thread would have, without closing the test's own connection.
        with mock.patch("alerthub.trigger.connection"), \
                mock.patch("alerthub.trigger._run") as run:
            thread.call_args.kwargs["target"]()
        run.assert_called_once()
        self.assertEqual(self.client.post("/tasks/alert-scan/?background=1").status_code, 404)

    def test_the_alert_check_sends_what_is_due_but_not_old_news(self):
        self.user = User.objects.create_user("asha", password="x")
        due, old = self.scheduled(timedelta(minutes=5)), self.scheduled(timedelta(days=3))
        answer = self.client.post("/tasks/alert-scan/", HTTP_X_ALERT_SCAN_TOKEN="secret")
        self.assertEqual(answer.json()["scheduled_sent"], 1)
        due.refresh_from_db()
        old.refresh_from_db()
        self.assertEqual((due.status, old.status),
                         (OutgoingNotification.SENT, OutgoingNotification.SCHEDULED))
