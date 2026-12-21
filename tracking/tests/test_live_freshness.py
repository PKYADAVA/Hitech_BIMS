# pylint: disable=no-member
"""The live dashboard's receipt time and ages.

A supervisor needs two different times for one position: when the phone took the
GPS fix (``recorded_at``, the phone's clock) and when this server stored it
(``received_at``). Only the second says how long the upload took, and only the
first says how old the position is. These tests keep the two apart, keep the
rest of the reply as it was, and check that the server's idea of "offline" is
not rewritten by how old a fix is.
"""

from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from hr.models import Employee
from tracking.api_views import _age_seconds, _iso
from tracking.models import (
    AppTrackingSettings,
    EmployeeGpsAttendance,
    EmployeeLiveLocation,
    TrackingSettings,
)
from tracking.services import app_tracking

from .test_apis import ApiTestCase

#: What each employee row carried before received_at and the ages were added.
OLD_ROW_KEYS = {
    "employee_id", "employee_code", "name", "photo", "designation", "warehouse", "group",
    "latitude", "longitude", "accuracy_m", "speed_kmh", "battery_pct", "network", "gps_enabled",
    "status", "is_checked_in", "address", "near", "current_customer", "recorded_at", "last_seen",
    "today_distance_km", "today_stops", "today_visits", "phone", "app_punch",
}
OLD_TOP_KEYS = {"enabled", "refresh_seconds", "tiles", "employees", "generated_at"}


class ReceiptTimeTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        self.employee = Employee.objects.create(full_name="Receipt Person")
        self.fix_time = timezone.now() - timedelta(minutes=3)
        self.row = EmployeeLiveLocation.objects.create(
            employee=self.employee, latitude="26.85", longitude="80.95", status="moving",
            recorded_at=self.fix_time)

    def live(self):
        _response, data = self.get_json(reverse("api_tracking_live"))
        return data, data["employees"][0]

    def stored_at(self, when):
        # update(), not save(): synced_at is auto_now and would be overwritten.
        EmployeeLiveLocation.objects.filter(pk=self.row.pk).update(synced_at=when)

    def test_the_reply_carries_the_stored_receipt_time(self):
        stored = timezone.now() - timedelta(minutes=2, seconds=58)
        self.stored_at(stored)
        _data, row = self.live()
        self.assertEqual(row["received_at"], stored.isoformat())

    def test_the_receipt_time_is_not_the_time_of_asking(self):
        stored = timezone.now() - timedelta(hours=5)
        self.stored_at(stored)
        first, row1 = self.live()
        second, row2 = self.live()
        self.assertEqual(row1["received_at"], stored.isoformat())
        self.assertEqual(row2["received_at"], row1["received_at"])
        self.assertNotEqual(row1["received_at"], first["generated_at"])

    def test_the_gps_time_is_untouched_and_separate(self):
        self.stored_at(self.fix_time + timedelta(seconds=7))
        _data, row = self.live()
        self.assertEqual(row["recorded_at"], self.fix_time.isoformat())
        self.assertEqual(row["received_at"], (self.fix_time + timedelta(seconds=7)).isoformat())
        self.assertNotEqual(row["recorded_at"], row["received_at"])

    def test_everything_that_was_there_still_is(self):
        data, row = self.live()
        self.assertTrue(OLD_TOP_KEYS <= set(data))
        self.assertTrue(OLD_ROW_KEYS <= set(row), OLD_ROW_KEYS - set(row))
        # And only these were added.
        self.assertEqual(set(row) - OLD_ROW_KEYS, {"received_at", "age_seconds", "seen_age_seconds"})
        self.assertEqual(set(data) - OLD_TOP_KEYS, set())

    def test_a_missing_receipt_time_is_none_not_an_error(self):
        self.assertIsNone(_iso(None))
        self.assertIsNone(_age_seconds(timezone.now(), None))
        self.assertEqual(_iso(self.fix_time), self.fix_time.isoformat())

    def test_age_is_counted_from_the_fix_not_from_the_upload(self):
        # Fixed three hours ago and uploaded a minute ago: the position is three hours old.
        self.row.recorded_at = timezone.now() - timedelta(hours=3)
        self.row.save()
        self.stored_at(timezone.now() - timedelta(minutes=1))
        _data, row = self.live()
        self.assertAlmostEqual(row["age_seconds"], 3 * 3600, delta=10)

    def test_seen_age_follows_the_heartbeat_and_fix_age_does_not(self):
        EmployeeLiveLocation.objects.filter(pk=self.row.pk).update(
            recorded_at=timezone.now() - timedelta(minutes=30), heartbeat_at=timezone.now())
        _data, row = self.live()
        self.assertAlmostEqual(row["age_seconds"], 1800, delta=10)
        self.assertLess(row["seen_age_seconds"], 10)

    def test_a_phone_clock_ahead_gives_age_zero_not_negative(self):
        EmployeeLiveLocation.objects.filter(pk=self.row.pk).update(
            recorded_at=timezone.now() + timedelta(seconds=40))
        _data, row = self.live()
        self.assertEqual(row["age_seconds"], 0)

    def test_an_old_fix_does_not_turn_the_status_offline(self):
        # A phone that has not moved: old fix, fresh heartbeat. It is online, with an old position.
        EmployeeLiveLocation.objects.filter(pk=self.row.pk).update(
            recorded_at=timezone.now() - timedelta(minutes=40), heartbeat_at=timezone.now(),
            status="idle")
        _data, row = self.live()
        self.assertEqual(row["status"], "idle")
        self.assertGreater(row["age_seconds"], 2000)

    def test_offline_still_comes_from_the_configured_threshold(self):
        settings_row = TrackingSettings.get_solo()
        settings_row.offline_after_minutes = 5
        settings_row.save()
        EmployeeLiveLocation.objects.filter(pk=self.row.pk).update(
            recorded_at=timezone.now() - timedelta(minutes=6), heartbeat_at=None)
        _data, row = self.live()
        self.assertEqual(row["status"], "offline")
        EmployeeLiveLocation.objects.filter(pk=self.row.pk).update(
            recorded_at=timezone.now() - timedelta(minutes=4))
        _data, row = self.live()
        self.assertNotEqual(row["status"], "offline")


class PhonePointReceiptTests(ApiTestCase):
    """The receipt time of a position that really came in through the phone's path."""

    def setUp(self):
        super().setUp()
        module = TrackingSettings.get_solo()
        module.enabled = True
        module.save()
        self.employee = Employee.objects.create(full_name="Phone Person")
        config = AppTrackingSettings.get_solo()
        config.enabled = True
        config.save()
        config.employees.set([self.employee])
        self.start = timezone.now() - timedelta(minutes=30)
        EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localtime(self.start).date(), check_in_at=self.start)

    def point(self, minutes_after_start, lat):
        return {"recorded_at": (self.start + timedelta(minutes=minutes_after_start)).isoformat(),
                "latitude": lat, "longitude": 82.53, "accuracy_m": 9, "speed_kmh": 0, "battery_pct": 60}

    def row(self):
        _response, data = self.get_json(reverse("api_tracking_live"))
        return next(e for e in data["employees"] if e["employee_id"] == self.employee.pk)

    def test_receipt_time_is_when_the_server_stored_it_and_the_gps_time_is_the_phones(self):
        fix = self.point(10, 26.40)
        before = timezone.now()
        result = app_tracking.accept_points(self.employee, [fix])
        after = timezone.now()
        self.assertEqual(result["accepted"], 1)
        row = self.row()
        self.assertEqual(row["recorded_at"], (self.start + timedelta(minutes=10)).isoformat())
        received = timezone.datetime.fromisoformat(row["received_at"])
        self.assertTrue(before <= received <= after, (before, received, after))
        # Uploaded 20 minutes after it was taken: the two times say so.
        self.assertGreater(received - timezone.datetime.fromisoformat(row["recorded_at"]), timedelta(minutes=19))

    def test_an_older_batch_arriving_later_does_not_move_the_pin_or_its_receipt_time(self):
        app_tracking.accept_points(self.employee, [self.point(20, 26.50)])
        shown = self.row()
        app_tracking.accept_points(self.employee, [self.point(5, 26.10)])   # taken earlier, sent later
        again = self.row()
        for field in ("latitude", "longitude", "recorded_at", "received_at"):
            self.assertEqual(again[field], shown[field], field)
        # The age keeps counting from the same fix, a moment later; it did not reset.
        self.assertAlmostEqual(again["age_seconds"], shown["age_seconds"], delta=5)

    def test_two_people_keep_their_own_receipt_times(self):
        other = Employee.objects.create(full_name="Other Person")
        AppTrackingSettings.get_solo().employees.add(other)
        EmployeeGpsAttendance.objects.create(
            employee=other, date=timezone.localtime(self.start).date(), check_in_at=self.start)
        app_tracking.accept_points(self.employee, [self.point(10, 26.40)])
        first = self.row()
        app_tracking.accept_points(other, [self.point(25, 26.90)])
        self.assertEqual(self.row()["received_at"], first["received_at"])   # the first person's did not move
        _response, data = self.get_json(reverse("api_tracking_live"))
        by_id = {e["employee_id"]: e for e in data["employees"]}
        self.assertEqual(float(by_id[other.pk]["latitude"]), 26.90)
        self.assertEqual(float(by_id[self.employee.pk]["latitude"]), 26.40)


class DashboardPageTests(ApiTestCase):
    def test_the_page_has_the_warning_the_legend_and_a_logic_block_free_of_template_tags(self):
        response = self.client.get(reverse("tracking_dashboard"))
        self.assertEqual(response.status_code, 200)
        page = response.content.decode()
        self.assertIn('id="trk-poll-warning"', page)
        self.assertIn("age of the GPS fix", page)
        start = page.index('<script id="trk-live-logic">')
        block = page[start:page.index("</script>", start)]
        self.assertNotIn("{%", block)
        self.assertNotIn("{{", block)
        self.assertIn("createPoller", block)
