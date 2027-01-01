# pylint: disable=no-member
"""Route recording from our own phone app: who, when, and what is left alone."""
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import Group, User
from django.forms.models import model_to_dict
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework_simplejwt.tokens import AccessToken

from hr.models import Employee
from tracking.models import (
    AppPhoneStatus,
    AppTrackingSettings,
    EmployeeGeofence,
    EmployeeGpsAttendance,
    EmployeeLiveLocation,
    EmployeeLocationHistory,
    EmployeeProviderMapping,
    EmployeeRoute,
    TrackingLog,
    TrackingProvider,
    TrackingSettings,
)
from user.models import GroupTabPermission

STATUS = "/api/v1/tracking/app-status"
POINTS = "/api/v1/tracking/app-points"


class PhoneTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("worker", password="x")
        self.group = Group.objects.create(name="Staff")
        self.user.groups.add(self.group)
        GroupTabPermission.objects.create(group=self.group, tab_code="self_attendance", can_view=True)
        self.employee = Employee.objects.create(full_name="A Kumar", user=self.user)
        module = TrackingSettings.get_solo()
        module.enabled = True
        module.save()
        self.start = timezone.now() - timedelta(minutes=30)

    # -- helpers

    def pin_clock(self, hour=12):
        """Make the clock read the middle of the local day, and keep it ticking from there.

        Several tests build a shift from "now minus a few hours" and then punch in or out "now" through
        the real routes. Run in the small hours (local time is IST), that start falls on the previous
        calendar day, so the second punch opens a new day's record instead of continuing the first and
        the test fails for a reason that has nothing to do with the code. With the clock pinned at midday
        the whole shift always sits inside one local day, whatever time the suite runs. The clock still
        moves forward in real time, so a later punch is still later than an earlier one.
        """
        real_now = timezone.now
        noon = timezone.localtime(real_now()).replace(hour=hour, minute=0, second=0, microsecond=0)
        shift = noon - real_now()
        patcher = mock.patch.object(timezone, "now", lambda: real_now() + shift)
        patcher.start()
        self.addCleanup(patcher.stop)

    def select(self, *employees, enabled=True):
        config = AppTrackingSettings.get_solo()
        config.enabled = enabled
        config.save()
        config.employees.set(employees or [self.employee])

    def check_in(self, out=None, start=None):
        start = start or self.start
        return EmployeeGpsAttendance.objects.create(
            employee=self.employee, date=timezone.localtime(start).date(),
            check_in_at=start, check_out_at=out)

    def headers(self, user=None):
        return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(user or self.user)}"}

    def status(self):
        answer = self.client.get(STATUS, **self.headers())
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["data"]

    def send(self, points, expect=200, owner=None):
        body = {"user": str(owner or self.user.pk), "points": points}
        answer = self.client.post(POINTS, json.dumps(body),
                                  content_type="application/json", **self.headers())
        self.assertEqual(answer.status_code, expect, answer.content)
        return answer.json().get("data")

    def point(self, seconds, lat=26.43, lng=82.53, **extra):
        return {"recorded_at": (self.start + timedelta(seconds=seconds)).isoformat(),
                "latitude": lat, "longitude": lng, "accuracy_m": 8,
                "speed_kmh": 20, "battery_pct": 70, **extra}

    def drive(self, count=10, step=0.001):
        return [self.point(30 * i, lat=26.43 + step * i) for i in range(1, count + 1)]

    # -- what the phone says about itself

    def report(self, expect=200, **phone):
        answer = self.client.post(STATUS, json.dumps({"phone": phone}),
                                  content_type="application/json", **self.headers())
        self.assertEqual(answer.status_code, expect, answer.content)

    def shown(self):
        User.objects.create_superuser("boss", password="x")
        self.client.login(username="boss", password="x")
        rows = self.client.get(reverse("api_tracking_app_tracking")).json()["employees"]
        return next(r["phone"] for r in rows if r["id"] == self.employee.pk)

    def test_the_phones_details_are_shown_to_hr(self):
        self.select()
        self.report(battery_pct=62, network="4g", location_on=True, location_always=False,
                    motion_allowed=False, battery_restricted=True, app_version="0.4.1")
        shown = self.shown()
        del shown["reported_at"]
        self.assertEqual(shown, {
            "battery_pct": 62, "network": "4g", "location_on": True, "location_always": False,
            "motion_allowed": False, "battery_restricted": True, "app_version": "0.4.1"})

    def test_what_it_does_not_know_is_not_overwritten(self):
        self.select()
        self.report(motion_allowed=False)
        self.report(battery_pct=40, motion_allowed=None)
        self.assertFalse(AppPhoneStatus.objects.get().motion_allowed)
        self.report(motion_allowed=True)
        self.assertTrue(AppPhoneStatus.objects.get().motion_allowed)

    def test_nonsense_is_left_unknown(self):
        self.select()
        self.report(battery_pct=900, network="<b>", location_on="yes", app_version="v" * 90)
        row = AppPhoneStatus.objects.get()
        self.assertEqual((row.battery_pct, row.network, row.location_on, len(row.app_version)),
                         (None, "", None, 20))
        answer = self.client.post(STATUS, json.dumps({"phone": "no"}),
                                  content_type="application/json", **self.headers())
        self.assertEqual(answer.status_code, 400)

    def test_the_dashboards_row_gets_battery_network_and_gps(self):
        self.select()
        self.check_in()
        self.send(self.drive())
        self.report(battery_pct=33, network="wifi", location_on=False)
        live = EmployeeLiveLocation.objects.get()
        self.assertEqual((live.battery_pct, live.network, live.gps_enabled), (33, "wifi", False))

    def test_nobody_is_kept_for_who_is_not_recorded(self):
        self.report(battery_pct=50)
        self.assertFalse(AppPhoneStatus.objects.exists())

    # -- who is recorded

    def test_off_until_switched_on_and_selected(self):
        self.check_in()
        self.assertEqual(self.status()["track"], False)
        self.send(self.drive(), expect=403)
        self.select(enabled=False)
        self.send(self.drive(), expect=403)
        other = Employee.objects.create(full_name="Someone Else")
        self.select(other)
        self.send(self.drive(), expect=403)
        self.assertFalse(EmployeeLocationHistory.objects.exists())

    def test_only_between_check_in_and_check_out(self):
        self.select()
        self.assertEqual(self.status()["reason"], "not_checked_in")
        record = self.check_in()
        state = self.status()
        self.assertTrue(state["track"])
        self.assertEqual(state["interval_seconds"], 30)
        record.check_out_at = timezone.now()
        record.save()
        self.assertFalse(self.status()["track"])

    def test_a_forgotten_check_in_is_not_a_shift(self):
        self.select()
        self.check_in(start=timezone.now() - timedelta(hours=17))
        self.assertFalse(self.status()["track"])

    def test_the_module_switch_and_the_attendance_right_still_apply(self):
        self.select()
        self.check_in()
        module = TrackingSettings.get_solo()
        module.enabled = False
        module.save()
        self.assertFalse(self.status()["track"])
        GroupTabPermission.objects.filter(group=self.group).update(can_view=False)
        self.assertEqual(self.client.get(STATUS, **self.headers()).status_code, 403)
        self.send(self.drive(), expect=403)

    def test_a_provider_tracked_employee_is_left_completely_alone(self):
        provider = TrackingProvider.objects.create(name="Vendor", api_url="https://example.invalid")
        mapping = EmployeeProviderMapping.objects.create(
            provider=provider, employee=self.employee, external_id="EM1")
        EmployeeLiveLocation.objects.create(
            employee=self.employee, provider=provider, latitude=10, longitude=70,
            recorded_at=self.start)
        self.select()
        self.check_in()
        before = [model_to_dict(o) for o in (provider, mapping, TrackingSettings.get_solo())]

        self.assertEqual(self.status()["reason"], "vendor")
        self.send(self.drive(), expect=403)

        live = EmployeeLiveLocation.objects.get()
        self.assertEqual((live.provider, float(live.latitude)), (provider, 10.0))
        self.assertFalse(EmployeeLocationHistory.objects.exists())
        for row in (provider, mapping):
            row.refresh_from_db()
        self.assertEqual(before, [model_to_dict(o) for o in (provider, mapping, TrackingSettings.get_solo())])

        # Once unmapped from the vendor, the app may take over.
        mapping.delete()
        self.assertTrue(self.status()["track"])

    # -- what is stored

    def test_points_become_history_route_and_live_position(self):
        self.pin_clock()  # the few minutes of points below must not straddle local midnight
        self.start = timezone.now() - timedelta(minutes=6)  # recent enough to be "online"
        self.select()
        self.check_in()
        result = self.send(self.drive())
        self.assertEqual((result["accepted"], result["duplicates"], result["track"]), (10, 0, True))
        route = EmployeeRoute.objects.get(employee=self.employee)
        self.assertAlmostEqual(float(route.total_distance_km), 1.0, delta=0.05)
        self.assertIsNone(route.provider)
        live = EmployeeLiveLocation.objects.get(employee=self.employee)
        self.assertEqual((live.status, live.battery_pct, live.is_checked_in, live.provider),
                         ("moving", 70, True, None))
        self.assertAlmostEqual(float(live.latitude), 26.44, places=5)

        again = self.send(self.drive())
        self.assertEqual((again["accepted"], again["duplicates"]), (0, 10))
        self.assertEqual(EmployeeLocationHistory.objects.count(), 10)

    def test_bad_points_are_counted_and_dropped(self):
        self.select()
        self.check_in()
        result = self.send([
            self.point(60), self.point(90, is_mock=True), self.point(120, accuracy_m=500),
            self.point(150, lat="x"), self.point(-3600), self.point(7200),
            {"latitude": 1, "longitude": 1, "recorded_at": "2026-13-45T99:00:00Z"}, "junk",
        ])
        self.assertEqual(result["accepted"], 1)
        self.assertEqual(result["rejected"], {"mock": 1, "accuracy": 1, "invalid": 3, "outside_shift": 2})

    def test_a_resting_phone_adds_no_distance(self):
        self.select()
        self.check_in()
        wander = [self.point(30 * i, lat=26.43 + (0.0001 if i % 2 else 0), speed_kmh=0)
                  for i in range(1, 41)]
        self.send(wander[:20])
        self.send(wander[20:])
        route = EmployeeRoute.objects.get()
        self.assertEqual(float(route.total_distance_km), 0)
        self.assertEqual(route.stops_count, 1)
        self.assertEqual(EmployeeLiveLocation.objects.get().status, "idle")
        # ...and moving off is counted again.
        self.send([self.point(1230, lat=26.435)])
        self.assertGreater(float(EmployeeRoute.objects.get().total_distance_km), 0.4)

    def test_offline_points_arrive_after_check_out(self):
        self.select()
        self.check_in(out=self.start + timedelta(minutes=10))
        result = self.send(self.drive(5) + [self.point(900)])
        self.assertEqual((result["accepted"], result["rejected"]["outside_shift"], result["track"]),
                         (5, 1, False))
        self.assertFalse(EmployeeLiveLocation.objects.get().is_checked_in)

    def test_leaving_a_geofence_raises_the_usual_alert(self):
        EmployeeGeofence.objects.create(
            name="Office", geofence_type="office", center_latitude=26.43,
            center_longitude=82.53, radius_m=150, alert_on_exit=True)
        self.select()
        self.check_in()
        self.send([self.point(30)])
        self.send([self.point(60, lat=26.45)])
        alert = TrackingLog.objects.get(event="geofence_exit")
        self.assertIn("Office", alert.message)

    def test_points_of_another_login_are_not_taken(self):
        self.select()
        self.check_in()
        self.send(self.drive(), expect=409, owner=self.user.pk + 1)
        self.assertFalse(EmployeeLocationHistory.objects.exists())

    def test_a_fix_without_accuracy_is_refused(self):
        self.select()
        self.check_in()
        result = self.send([self.point(60, accuracy_m=None)])
        self.assertEqual((result["accepted"], result["rejected"]["accuracy"]), (0, 1))

    def test_nothing_past_sixteen_hours_even_when_closed_late(self):
        self.start = timezone.now() - timedelta(hours=40)
        self.select()
        self.check_in(out=self.start + timedelta(hours=30))
        result = self.send([self.point(15 * 3600), self.point(17 * 3600)])
        self.assertEqual((result["accepted"], result["rejected"]["outside_shift"]), (1, 1))

    def test_a_late_batch_reports_every_crossing_and_no_offline(self):
        EmployeeGeofence.objects.create(
            name="Farm", geofence_type="office", center_latitude=26.45,
            center_longitude=82.53, radius_m=150, alert_on_entry=True, alert_on_exit=True)
        self.start = timezone.now() - timedelta(hours=3)
        self.select()
        self.check_in()
        self.send([self.point(30)])
        self.send([self.point(60, lat=26.45), self.point(90, lat=26.47)])
        events = list(TrackingLog.objects.filter(log_type="alert")
                      .order_by("pk").values_list("event", flat=True))
        self.assertEqual(events, ["geofence_entry", "geofence_exit"])

    def test_batch_limits(self):
        self.select()
        self.send([], expect=400)
        self.send([self.point(1)] * 201, expect=400)


class PageTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("manager", password="x")
        self.group = Group.objects.create(name="HR")
        self.user.groups.add(self.group)
        self.employee = Employee.objects.create(full_name="A Kumar")
        self.url = reverse("api_tracking_app_tracking")
        self.client.force_login(self.user)

    def grant(self, **flags):
        GroupTabPermission.objects.update_or_create(
            group=self.group, tab_code="tracking_app_tracking", defaults=flags)

    def save(self, **body):
        return self.client.post(self.url, json.dumps(body), content_type="application/json")

    def test_looking_is_not_changing(self):
        self.grant(can_view=True)
        self.assertEqual(self.client.get(reverse("tracking_app_tracking")).status_code, 200)
        self.assertEqual(self.client.get(self.url).json()["enabled"], False)
        refused = self.save(enabled=True, employee_ids=[self.employee.pk])
        self.assertEqual(refused.status_code, 403, refused.content)
        self.assertFalse(AppTrackingSettings.get_solo().enabled)

    def test_saving_with_the_right_and_nothing_else_changes(self):
        self.grant(can_view=True, can_add=True, can_edit=True)
        before = model_to_dict(TrackingSettings.get_solo())
        answer = self.save(enabled=True, employee_ids=[self.employee.pk])
        self.assertEqual(answer.status_code, 200, answer.content)
        row = next(r for r in answer.json()["employees"] if r["id"] == self.employee.pk)
        self.assertEqual((row["selected"], row["has_login"], row["vendor"]), (True, False, False))
        self.assertEqual(model_to_dict(TrackingSettings.get_solo()), before)
        self.assertTrue(TrackingLog.objects.filter(log_type="audit").exists())
        self.assertEqual(self.save(employee_ids="all").status_code, 400)

    def test_edit_is_the_right_that_saves(self):
        self.grant(can_view=True, can_add=True, can_edit=False, can_update=False)
        self.assertEqual(self.save(enabled=True, employee_ids=[]).status_code, 403)
        self.grant(can_view=True, can_add=False, can_edit=True, can_update=None)
        self.assertEqual(self.save(enabled=True, employee_ids=[]).status_code, 200)

    def test_no_right_no_page(self):
        self.grant(can_view=False)
        self.assertNotEqual(self.client.get(self.url).status_code, 200)
