"""The pilot switch for the phone's automatic sync: off unless HR ticks a person,
and each phone learns only about its own login."""

import json

from django.test import TestCase
from django.urls import reverse

from hr.models import Employee
from user.models import User

from ..models import (
    AppTrackingSettings,
    EmployeeLocationHistory,
    EmployeeProviderMapping,
    TrackingProvider,
    TrackingSettings,
)
from . import test_app_tracking as phone

STATUS = phone.STATUS
POINTS = phone.POINTS

PAGE_API = "api_tracking_app_tracking"


class AutoSyncSwitchTests(TestCase):
    # The phone tests' helpers, without running those tests a second time.
    setUp = phone.PhoneTests.setUp
    select = phone.PhoneTests.select
    check_in = phone.PhoneTests.check_in
    headers = phone.PhoneTests.headers
    status = phone.PhoneTests.status
    send = phone.PhoneTests.send
    point = phone.PhoneTests.point
    drive = phone.PhoneTests.drive

    def switch(self, *employees):
        AppTrackingSettings.get_solo().auto_sync_employees.set(employees)

    def other(self, username="other"):
        user = User.objects.create_user(username, password="x")
        user.groups.add(self.group)
        return user, Employee.objects.create(full_name="Someone Else", user=user)

    def test_off_for_everyone_until_ticked(self):
        self.select()
        self.check_in()
        self.assertEqual(AppTrackingSettings.get_solo().auto_sync_employees.count(), 0)
        state = self.status()
        self.assertTrue(state["track"])
        self.assertIs(state["auto_sync"], False)

    def test_on_only_for_the_ticked_person(self):
        user, employee = self.other()
        self.select(self.employee, employee)
        self.switch(self.employee)
        self.check_in()
        self.assertIs(self.status()["auto_sync"], True)
        theirs = self.client.get(STATUS, **self.headers(user)).json()["data"]
        self.assertIs(theirs["auto_sync"], False)

    def test_the_answer_says_whose_it_is(self):
        user, employee = self.other()
        self.select(self.employee, employee)
        self.switch(employee)
        self.assertEqual(self.status()["user"], str(self.user.pk))
        theirs = self.client.get(STATUS, **self.headers(user)).json()["data"]
        self.assertEqual(theirs["user"], str(user.pk))
        # One person's answer carries nothing about another.
        self.assertIs(self.status()["auto_sync"], False)
        self.assertEqual(set(self.status()),
                         {"track", "selected", "reason", "since", "interval_seconds", "auto_sync", "user"})

    def test_a_tick_means_nothing_without_recording(self):
        self.switch(self.employee)
        for enabled, employees in ((True, [self.other()[1]]), (False, [self.employee])):
            self.select(*employees, enabled=enabled)
            self.assertIs(self.status()["auto_sync"], False)

    def test_off_when_the_module_is_off_or_the_person_has_left_or_has_a_provider(self):
        self.select()
        self.switch(self.employee)
        self.assertIs(self.status()["auto_sync"], True)

        module = TrackingSettings.get_solo()
        module.enabled = False
        module.save()
        self.assertIs(self.status()["auto_sync"], False)
        module.enabled = True
        module.save()

        self.employee.relieve = True
        self.employee.save()
        self.assertIs(self.status()["auto_sync"], False)
        self.employee.relieve = False
        self.employee.save()

        provider = TrackingProvider.objects.create(name="Vendor", api_url="https://example.invalid")
        EmployeeProviderMapping.objects.create(
            provider=provider, employee=self.employee, external_id="EM1")
        self.assertIs(self.status()["auto_sync"], False)

    def test_a_login_with_no_employee_is_off(self):
        clerk = User.objects.create_user("clerk", password="x")
        clerk.groups.add(self.group)
        state = self.client.get(STATUS, **self.headers(clerk)).json()["data"]
        self.assertIs(state["auto_sync"], False)

    def test_points_are_taken_the_same_with_the_switch_off(self):
        # The switch decides only whether the phone sends by itself.
        self.select()
        self.check_in()
        self.send(self.drive())
        self.assertEqual(EmployeeLocationHistory.objects.count(), 10)

    # -- the answer to an upload

    def upload(self, points, events=None):
        body = {"user": str(self.user.pk), "points": points, "events": events or []}
        answer = self.client.post(POINTS, json.dumps(body),
                                  content_type="application/json", **self.headers())
        # The phone takes exactly this as its points having arrived (acknowledges,
        # routeRecording.ts). Changing the shape stops its automatic sync.
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertIs(answer.json()["success"], True)
        data = answer.json()["data"]
        self.assertIsInstance(data["track"], bool)
        self.assertEqual(
            data["accepted"] + data["duplicates"] + sum(data["rejected"].values()), len(points))
        return data

    def test_an_upload_is_answered_with_counts_for_every_point_sent(self):
        self.select()
        self.check_in()
        self.upload(self.drive(3))
        mixed = self.drive(4) + [
            self.point(200, is_mock=True), self.point(210, accuracy_m=500),
            {"recorded_at": "not a time"}, self.point(-86400),
        ]
        data = self.upload(mixed)
        self.assertEqual((data["accepted"], data["duplicates"]), (1, 3))
        self.assertEqual(sum(data["rejected"].values()), 4)

    def test_a_time_sent_twice_is_counted_once(self):
        self.select()
        self.check_in()
        body = {"user": str(self.user.pk), "points": [self.point(30), self.point(30)]}
        data = self.client.post(POINTS, json.dumps(body), content_type="application/json",
                                **self.headers()).json()["data"]
        self.assertEqual((data["accepted"], data["duplicates"]), (1, 0))

    def test_changes_are_answered_for_too(self):
        self.select()
        self.check_in()
        event = {"event": "gps_off", "airplane": False,
                 "recorded_at": self.point(60)["recorded_at"]}
        data = self.upload([], [event])
        self.assertEqual(data["events"]["accepted"], 1)
        self.assertEqual(set(data["events"]["rejected"].values()), {0})

    # -- the App Tracking page

    def page(self):
        User.objects.create_superuser("boss", password="x")
        self.client.login(username="boss", password="x")

    def save(self, expect=200, **body):
        answer = self.client.post(
            reverse(PAGE_API),
            json.dumps({"enabled": True, "employee_ids": [self.employee.pk], **body}),
            content_type="application/json")
        self.assertEqual(answer.status_code, expect, answer.content)
        return answer.json()

    def ticked(self):
        rows = self.client.get(reverse(PAGE_API)).json()["employees"]
        return [r["id"] for r in rows if r["auto_sync"]]

    def test_hr_ticks_and_unticks_a_person(self):
        self.page()
        self.save(auto_sync_ids=[self.employee.pk])
        self.assertEqual(self.ticked(), [self.employee.pk])
        self.save(auto_sync_ids=[])
        self.assertEqual(self.ticked(), [])

    def test_a_save_that_does_not_mention_it_leaves_it_alone(self):
        self.page()
        self.switch(self.employee)
        self.save()
        self.assertEqual(self.ticked(), [self.employee.pk])

    def test_a_bad_list_is_refused_and_changes_nothing(self):
        self.page()
        self.switch(self.employee)
        for wrong in ("all", [str(self.employee.pk)], {"id": 1}):
            self.save(expect=400, auto_sync_ids=wrong)
        self.assertEqual(self.ticked(), [self.employee.pk])

    def test_the_page_has_the_column(self):
        self.page()
        page = self.client.get(reverse("tracking_app_tracking"))
        self.assertContains(page, "Background sync (pilot)")
        self.assertContains(page, "auto_sync_ids")

