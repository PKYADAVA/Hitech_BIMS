# pylint: disable=no-member
"""Each person's own Punch In / Out places: who is checked, what is marked,
what is refused."""
import json

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from hr.models import Employee
from tracking.models import EmployeeGeofence, EmployeeGpsAttendance, PunchPlaceRule
from tracking.services import report_service

from .test_website_punch import PHONE, Base

NEAR = {"latitude": "12.9001", "longitude": "77.6"}  # ~11 m from the office
FAR = {"latitude": "12.92", "longitude": "77.6"}     # ~2.2 km from it


class PlacesBase(Base):
    def setUp(self):
        super().setUp()
        self.office = self.place("Head Office", "12.9", "77.6")

    def place(self, name, latitude, longitude, radius=200, **extra):
        return EmployeeGeofence.objects.create(
            name=name, geofence_type="office", center_latitude=latitude,
            center_longitude=longitude, radius_m=radius, **extra)

    def rule(self, places=None, **values):
        rule = PunchPlaceRule.objects.create(employee=self.employee, **values)
        rule.places.set(places or [self.office])
        return rule

    def punch(self, event, where, **extra):
        return self.client.post(f"{PHONE}/{event}", {**where, **extra}, **self.phone)

    def record(self):
        return EmployeeGpsAttendance.objects.get(employee=self.employee)

    def notes(self):
        return self.record().punch_outside.splitlines()


class CheckTests(PlacesBase):
    def test_nobody_is_checked_without_their_own_rule(self):
        other = Employee.objects.create(full_name="B Rao")
        theirs = PunchPlaceRule.objects.create(employee=other, when_outside="refuse")
        theirs.places.set([self.office])
        self.assertEqual(self.punch("check_in", FAR).status_code, 200)
        self.assertEqual(self.notes(), [])

    def test_a_punch_near_the_place_is_not_marked(self):
        self.rule()
        self.assertEqual(self.punch("check_in", NEAR).status_code, 200)
        self.assertEqual(self.notes(), [])

    def test_from_too_far_it_is_saved_and_marked_with_the_distance(self):
        self.rule()
        answer = self.punch("check_in", FAR)
        self.assertEqual(answer.status_code, 200)
        self.assertNotIn("Head Office", answer.content.decode())
        self.assertIsNotNone(self.record().check_in_at)
        (note,) = self.notes()
        self.assertIn("Punch In", note)
        self.assertIn("2.2 km from Head Office", note)

    def test_refuse_saves_nothing_and_says_how_far(self):
        self.rule(when_outside="refuse")
        answer = self.punch("check_in", FAR)
        self.assertEqual(answer.status_code, 400)
        self.assertIn("2.2 km from Head Office", answer.content.decode())
        self.assertIn("within 200 m", answer.content.decode())
        self.assertFalse(EmployeeGpsAttendance.objects.exists())

    def test_the_website_is_checked_like_the_phone(self):
        self.rule(when_outside="refuse")
        answer = self.client.post(reverse("self_attendance_check_in"), FAR)
        self.assertEqual(answer.status_code, 400)
        answer = self.client.post(reverse("self_attendance_check_in"), NEAR)
        self.assertEqual(answer.status_code, 200)

    def test_any_one_of_their_places_will_do(self):
        farm = self.place("North Farm", "12.92", "77.6")
        self.rule([self.office, farm], when_outside="refuse")
        self.assertEqual(self.punch("check_in", FAR).status_code, 200)
        self.assertEqual(self.notes(), [])

    def test_the_nearest_place_is_named(self):
        farm = self.place("North Farm", "12.93", "77.6")
        self.rule([self.office, farm])
        self.punch("check_in", FAR)
        self.assertIn("1.1 km from North Farm", self.notes()[0])

    def test_their_own_radius_replaces_the_place_s(self):
        self.rule(radius_m=3000, when_outside="refuse")
        self.assertEqual(self.punch("check_in", FAR).status_code, 200)
        self.assertEqual(self.notes(), [])

    def test_punch_in_only_leaves_punch_out_alone(self):
        self.rule(on_punch_out=False, when_outside="refuse")
        self.assertEqual(self.punch("check_in", NEAR).status_code, 200)
        self.assertEqual(self.punch("check_out", FAR).status_code, 200)
        self.assertEqual(self.notes(), [])

    def test_punch_out_only_leaves_punch_in_alone(self):
        self.rule(on_punch_in=False)
        self.punch("check_in", FAR)
        self.assertEqual(self.notes(), [])
        self.punch("check_out", FAR)
        self.assertIn("Punch Out", self.notes()[0])

    def test_a_refused_punch_out_leaves_the_day_open(self):
        self.rule(when_outside="refuse")
        self.punch("check_in", NEAR)
        self.assertEqual(self.punch("check_out", FAR).status_code, 400)
        self.assertIsNone(self.record().check_out_at)

    def test_a_punch_out_made_without_signal_is_marked_never_refused(self):
        self.rule(when_outside="refuse")
        self.punch("check_in", NEAR)
        answer = self.punch("check_out", FAR, occurred_at=timezone.now().isoformat())
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertIsNotNone(self.record().check_out_at)
        self.assertIn("Punch Out", self.notes()[0])

    def test_every_punch_from_away_stays_noted(self):
        self.rule()
        for event, where in [("check_in", FAR), ("check_out", FAR),
                             ("check_in", NEAR), ("check_out", NEAR)]:
            self.assertEqual(self.punch(event, where).status_code, 200)
        self.assertEqual([n.split()[1] for n in self.notes()], ["In", "Out"])

    def test_a_switched_off_place_is_ignored(self):
        self.office.is_active = False
        self.office.save()
        self.rule(when_outside="refuse")
        self.assertEqual(self.punch("check_in", FAR).status_code, 200)
        self.assertEqual(self.notes(), [])


class HrTests(PlacesBase):
    def setUp(self):
        super().setUp()
        self.admin = User.objects.create_superuser("boss", password="x")
        self.client.force_login(self.admin)
        self.url = reverse("api_tracking_app_tracking")

    def entry(self, **changes):
        return {"employee_id": self.employee.pk, "place_ids": [self.office.pk], "radius_m": None,
                "when_outside": "mark", "on_punch_in": True, "on_punch_out": True, **changes}

    def save(self, **body):
        return self.client.post(self.url, json.dumps({"enabled": False, "employee_ids": [], **body}),
                                content_type="application/json")

    def row(self, answer):
        return next(r for r in answer.json()["employees"] if r["id"] == self.employee.pk)

    def test_each_person_keeps_their_own_settings(self):
        other = Employee.objects.create(full_name="B Rao")
        farm = self.place("North Farm", "12.92", "77.6")
        answer = self.save(punch_places=[
            self.entry(radius_m=500, when_outside="refuse", on_punch_out=False),
            self.entry(employee_id=other.pk, place_ids=[farm.pk, self.office.pk]),
        ])
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(self.row(answer)["punch_places"], {
            "place_ids": [self.office.pk], "radius_m": 500, "when_outside": "refuse",
            "on_punch_in": True, "on_punch_out": False})
        theirs = PunchPlaceRule.objects.get(employee=other)
        self.assertEqual(theirs.places.count(), 2)
        self.assertEqual((theirs.radius_m, theirs.when_outside), (None, "mark"))
        self.assertEqual({p["name"] for p in answer.json()["places"]}, {"Head Office", "North Farm"})

    def test_unticking_removes_and_saving_without_the_list_keeps(self):
        self.save(punch_places=[self.entry()])
        self.save()
        self.assertEqual(PunchPlaceRule.objects.count(), 1)
        answer = self.save(punch_places=[])
        self.assertEqual(PunchPlaceRule.objects.count(), 0)
        self.assertIsNone(self.row(answer)["punch_places"])

    def test_a_mistake_changes_nothing(self):
        for wrong in [self.entry(place_ids=[]), self.entry(place_ids=[999999]),
                      self.entry(radius_m=5), self.entry(radius_m="500"),
                      self.entry(when_outside="ignore"),
                      self.entry(on_punch_in=False, on_punch_out=False),
                      self.entry(employee_id=999999)]:
            answer = self.save(punch_places=[wrong], gate_ids=[self.employee.pk])
            self.assertEqual(answer.status_code, 400, wrong)
        self.assertEqual(PunchPlaceRule.objects.count(), 0)
        self.assertEqual(self.client.get(self.url).json()["employees"][0]["punch_gate"], False)

    def test_hr_sees_the_mark_on_the_map_and_in_the_report(self):
        self.rule()
        self.client.force_login(self.user)
        self.punch("check_in", FAR)
        self.client.force_login(self.admin)
        today = timezone.localdate()
        answer = self.client.get(reverse("api_tracking_attendance"), {"date": today.isoformat()})
        self.assertIn("2.2 km from Head Office", answer.json()["records"][0]["punch_outside"])
        report = report_service.attendance_gps(today, today)
        self.assertIn("2.2 km from Head Office", report["rows"][0]["punch_outside"])
        self.assertEqual(report["summary"]["Punched away from their places"], 1)

    def test_the_page_offers_the_setting(self):
        page = self.client.get(reverse("tracking_app_tracking"))
        self.assertContains(page, "Punch places")
