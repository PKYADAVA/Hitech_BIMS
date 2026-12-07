"""The phone's error reports: accepted, scrubbed again, capped, and purgeable.

The phone removes secrets before it sends. These tests pin that the server does
not rely on that: whatever arrives is scrubbed, clipped and bounded.
"""
import json
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from api.models import MobileEvent
from api.monitoring import MAX_EVENTS_PER_USER_PER_HOUR, scrub_text, scrub_value

URL = "/api/v1/monitoring/events"
JWT = ("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyX2lkIjoxfQ."
       "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")


class ScrubTests(SimpleTestCase):

    def test_text_loses_tokens_emails_and_long_numbers(self):
        out = scrub_text(f"{JWT} Bearer abcdefgh1234 a@b.co 9876543210")
        for leaked in ("eyJ", "abcdefgh1234", "a@b.co", "9876543210"):
            self.assertNotIn(leaked, out)

    def test_short_numbers_survive(self):
        self.assertEqual(scrub_text("HTTP 500 after 3 tries"), "HTTP 500 after 3 tries")

    def test_sensitive_keys_are_redacted(self):
        out = scrub_value({"password": "x", "accessToken": "y", "amount": 5, "mobile": "1",
                           "status": 500, "path": "/api/v1/x"})
        self.assertEqual(out["password"], "[redacted]")
        self.assertEqual(out["accessToken"], "[redacted]")
        self.assertEqual(out["amount"], "[redacted]")
        self.assertEqual(out["mobile"], "[redacted]")
        self.assertEqual(out["status"], 500)
        self.assertEqual(out["path"], "/api/v1/x")

    def test_nested_values_are_scrubbed(self):
        out = scrub_value({"a": {"b": [{"Authorization": "Bearer abcdefgh1234"}]}})
        self.assertEqual(out["a"]["b"][0]["Authorization"], "[redacted]")

    def test_depth_width_and_length_are_bounded(self):
        deep = {"v": 1}
        for _ in range(20):
            deep = {"n": deep}
        self.assertIn("[truncated]", json.dumps(scrub_value(deep)))
        self.assertLessEqual(len(scrub_value({f"k{i}": i for i in range(200)})), 30)
        self.assertLessEqual(len(scrub_value(list(range(500)))), 20)
        self.assertLessEqual(len(scrub_text("x" * 5000)), 500)

    def test_unknown_types_are_hidden(self):
        self.assertEqual(scrub_value(object()), "[redacted]")


class EndpointTests(TestCase):

    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.user = User.objects.create_user("mon", "m@x.com", "Str0ngPass!")
        token = RefreshToken.for_user(self.user).access_token
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def post(self, body, auth=True):
        return self.client.post(URL, data=json.dumps(body), content_type="application/json",
                                **(self.auth if auth else {}))

    def event(self, **over):
        e = {"type": "api_error", "message": "boom", "count": 1}
        e.update(over)
        return e

    def test_it_stores_a_batch_with_its_context(self):
        r = self.post({
            "device_id": "dev-1",
            "context": {"app_version": "0.3.4", "os": "android", "os_version": "16",
                        "device_model": "moto", "ota_update_id": None, "runtime_version": "0.3.4"},
            "events": [self.event(), self.event(type="startup", message="ok",
                                                detail={"duration_ms": 1800})],
        })
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["received"], 2)
        rows = MobileEvent.objects.order_by("id")
        self.assertEqual(rows.count(), 2)
        self.assertEqual(rows[0].user, self.user)
        self.assertEqual(rows[0].device_id, "dev-1")
        self.assertEqual(rows[0].app_version, "0.3.4")
        self.assertEqual(rows[0].device_model, "moto")
        self.assertEqual(rows[1].detail, {"duration_ms": 1800})

    def test_it_requires_sign_in(self):
        self.assertEqual(self.post({"events": [self.event()]}, auth=False).status_code, 401)
        self.assertEqual(MobileEvent.objects.count(), 0)

    def test_it_scrubs_what_arrives_even_if_the_phone_did_not(self):
        self.post({"events": [self.event(
            message=f"failed {JWT} for a@b.co",
            detail={"password": "hunter2", "headers": {"Authorization": f"Bearer {JWT}"},
                    "status": 500})]})
        row = MobileEvent.objects.get()
        blob = row.message + json.dumps(row.detail)
        for leaked in ("eyJ", "hunter2", "a@b.co"):
            self.assertNotIn(leaked, blob)
        self.assertEqual(row.detail["status"], 500)

    def test_an_unknown_event_type_is_refused(self):
        self.assertEqual(self.post({"events": [self.event(type="nope")]}).status_code, 400)

    def test_an_empty_batch_is_refused(self):
        self.assertEqual(self.post({"events": []}).status_code, 400)

    def test_more_than_twenty_events_in_one_request_is_refused(self):
        r = self.post({"events": [self.event(message=f"e{i}") for i in range(21)]})
        self.assertEqual(r.status_code, 400)

    def test_oversized_context_is_refused_not_stored(self):
        r = self.post({"context": {"app_version": "x" * 100}, "events": [self.event()]})
        self.assertEqual(r.status_code, 400)

    def test_an_hourly_cap_stops_a_looping_phone(self):
        MobileEvent.objects.bulk_create([
            MobileEvent(user=self.user, event_type="api_error", message="x")
            for _ in range(MAX_EVENTS_PER_USER_PER_HOUR)])
        r = self.post({"events": [self.event()]})
        self.assertEqual(r.status_code, 429)
        self.assertEqual(r["Retry-After"], "3600")
        self.assertEqual(MobileEvent.objects.count(), MAX_EVENTS_PER_USER_PER_HOUR)

    def test_the_cap_is_per_user(self):
        other = get_user_model().objects.create_user("other", "o@x.com", "Str0ngPass!")
        MobileEvent.objects.bulk_create([
            MobileEvent(user=other, event_type="api_error", message="x")
            for _ in range(MAX_EVENTS_PER_USER_PER_HOUR)])
        self.assertEqual(self.post({"events": [self.event()]}).status_code, 200)

    def test_it_touches_no_transaction_data(self):
        # A report is not a transaction: it must leave the idempotency table alone.
        from api.models import IdempotencyRecord
        self.post({"events": [self.event()]})
        self.assertEqual(IdempotencyRecord.objects.count(), 0)


class PurgeTests(TestCase):

    def test_it_deletes_only_old_reports(self):
        old = MobileEvent.objects.create(event_type="api_error", message="old")
        MobileEvent.objects.filter(pk=old.pk).update(
            received_at=timezone.now() - timedelta(days=45))
        MobileEvent.objects.create(event_type="api_error", message="new")
        out = StringIO()
        call_command("purge_mobile_events", "--days", "30", stdout=out)
        self.assertEqual(list(MobileEvent.objects.values_list("message", flat=True)), ["new"])

    def test_dry_run_deletes_nothing(self):
        old = MobileEvent.objects.create(event_type="api_error", message="old")
        MobileEvent.objects.filter(pk=old.pk).update(
            received_at=timezone.now() - timedelta(days=45))
        call_command("purge_mobile_events", "--dry-run", stdout=StringIO())
        self.assertEqual(MobileEvent.objects.count(), 1)
