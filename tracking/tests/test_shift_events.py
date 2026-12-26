# pylint: disable=no-member
"""Location and internet going off during a shift, and a punch out sent late."""
import json
from datetime import timedelta
from unittest import mock

from django.contrib.auth.models import User
from django.utils import timezone

from tracking.models import EmployeeGpsAttendance, EmployeeShiftEvent, TrackingSettings
from tracking.services.shift_events import shift_gaps

from .test_app_tracking import POINTS, PhoneTests

PUNCH = "/api/v1/hr/my-attendance/check_out"


class ShiftBase(PhoneTests):
    """The helpers of PhoneTests, without running its tests again."""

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

    def event(self, seconds, kind, **extra):
        return {"event": kind, "recorded_at": (self.start + timedelta(seconds=seconds)).isoformat(),
                **extra}

    def report(self, events, points=(), expect=200):
        body = {"user": str(self.user.pk), "points": list(points), "events": list(events)}
        answer = self.client.post(POINTS, json.dumps(body), content_type="application/json",
                                  **self.headers())
        self.assertEqual(answer.status_code, expect, answer.content)
        return answer.json().get("data")


for _name in [name for name in dir(PhoneTests) if name.startswith("test")]:
    setattr(ShiftBase, _name, None)
del PhoneTests


class ShiftEventTests(ShiftBase):
    def setUp(self):
        super().setUp()
        self.select()
        self.record = self.check_in()

    def gaps(self):
        self.record.refresh_from_db()
        return [(g["channel"], round((g["from"] - self.start).total_seconds()),
                 None if g["to"] is None else round((g["to"] - self.start).total_seconds()),
                 g["ongoing"]) for g in shift_gaps(self.record)]

    def test_events_are_stored_once_and_paired_into_gaps(self):
        events = [self.event(60, "gps_off"), self.event(300, "gps_on"),
                  self.event(400, "net_off", airplane=True), self.event(500, "net_on")]
        self.assertEqual(self.report(events)["events"]["accepted"], 4)
        self.assertEqual(self.report(events)["events"]["accepted"], 0)
        self.assertEqual(self.gaps(), [("gps", 60, 300, False), ("net", 400, 500, False)])
        self.assertTrue(shift_gaps(self.record)[1]["airplane"])

    def test_the_order_they_arrive_in_and_repeats_do_not_matter(self):
        self.report([self.event(300, "gps_on"), self.event(62, "gps_off"),
                     self.event(60, "gps_off"), self.event(302, "gps_on")])
        self.assertEqual(self.gaps(), [("gps", 60, 300, False)])

    def test_a_gap_still_open_runs_to_now_and_punching_out_ends_it(self):
        self.report([self.event(60, "gps_off")])
        self.assertEqual(self.gaps(), [("gps", 60, None, True)])
        self.record.check_out_at = self.start + timedelta(seconds=600)
        self.record.save()
        self.assertEqual(self.gaps(), [("gps", 60, 600, False)])

    def test_nothing_outside_a_shift_or_unknown_is_kept(self):
        self.record.check_out_at = self.start + timedelta(seconds=600)
        self.record.save()
        result = self.report([self.event(-3600, "gps_off"), self.event(3600, "gps_on"),
                              self.event(100, "camera_off"),
                              {"event": "gps_off", "recorded_at": "yesterday"}])
        self.assertEqual(result["events"]["rejected"], {"invalid": 2, "outside_shift": 2})
        self.assertFalse(EmployeeShiftEvent.objects.exists())

    def test_points_and_events_travel_together_and_an_empty_batch_is_refused(self):
        result = self.report([self.event(60, "net_off")], points=self.drive(3))
        self.assertEqual((result["accepted"], result["events"]["accepted"]), (3, 1))
        self.report([], expect=400)

    def test_route_history_shows_the_gap_and_where_it_was(self):
        self.report([self.event(100, "gps_off"), self.event(400, "gps_on")],
                    points=[self.point(90, lat=26.40), self.point(420, lat=26.45)])
        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        day = timezone.localtime(self.start).date().isoformat()
        data = self.client.get(f"/api/tracking/route/?employee={self.employee.pk}&date={day}").json()
        gap = data["gaps"][0]
        self.assertEqual((gap["channel"], gap["minutes"], gap["before"][0], gap["after"][0]),
                         ("gps", 5, 26.4, 26.45))
        self.assertIn("gps_off", [entry["type"] for entry in data["timeline"]])
        page = self.client.get("/tracking/routes/")
        self.assertContains(page, "Location off")

    def test_app_tracking_lists_the_time_location_was_off(self):
        self.report([self.event(100, "gps_off"), self.event(400, "gps_on"),
                     self.event(500, "net_off")])
        self.client.force_login(User.objects.create_superuser("boss", "b@example.com", "x"))
        rows = self.client.get("/api/tracking/app-tracking/").json()["employees"]
        row = next(r for r in rows if r["id"] == self.employee.pk)
        self.assertEqual([(g["minutes"], g["ongoing"]) for g in row["location_gaps"]], [(5, False)])


class OfflinePunchOutTests(ShiftBase):
    def setUp(self):
        super().setUp()
        self.select()
        self.start = timezone.now() - timedelta(hours=3)
        self.record = self.check_in()
        settings = TrackingSettings.get_solo()
        settings.selfie_mode = "optional"
        settings.save()

    def punch(self, at=None):
        body = {"latitude": "26.43", "longitude": "82.53"}
        if at is not None:
            body["occurred_at"] = at.isoformat() if hasattr(at, "isoformat") else at
        return self.client.post(PUNCH, body, **self.headers())

    def test_it_is_recorded_at_the_time_it_was_made_and_marked(self):
        made = timezone.now() - timedelta(hours=1)
        self.assertEqual(self.punch(made).status_code, 200)
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, made)
        self.assertIn("punched out offline", self.record.remarks.lower())  # saved title-cased

    def test_sending_it_again_is_not_an_error(self):
        made = timezone.now() - timedelta(hours=1)
        self.punch(made)
        self.assertEqual(self.punch(made).status_code, 200)
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, made)

    def test_a_night_shift_older_than_16_hours_by_now_still_takes_it(self):
        self.record.check_in_at = timezone.now() - timedelta(hours=30)
        self.record.date = timezone.localtime(self.record.check_in_at).date()
        self.record.save()
        made = self.record.check_in_at + timedelta(hours=9)
        self.assertEqual(self.punch(made).status_code, 200)
        self.record.refresh_from_db()
        self.assertEqual(self.record.check_out_at, made)

    def test_times_that_cannot_be_right_are_refused(self):
        now = timezone.now()
        for wrong in (now + timedelta(hours=1), now - timedelta(days=8),
                      self.start - timedelta(minutes=5), "soon"):
            answer = self.punch(wrong)
            self.assertEqual(answer.status_code, 400, (wrong, answer.content))
        self.assertIsNone(EmployeeGpsAttendance.objects.get().check_out_at)

    def test_points_made_before_it_are_accepted_after_it(self):
        self.punch(self.start + timedelta(minutes=10))
        result = self.send([self.point(60), self.point(1200)])
        self.assertEqual((result["accepted"], result["rejected"]["outside_shift"]), (1, 1))
