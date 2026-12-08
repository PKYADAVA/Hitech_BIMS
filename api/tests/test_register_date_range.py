"""The phone's From and To are answered by the server on every dated list."""
import re
from datetime import date
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.db import models
from django.test import SimpleTestCase, TestCase
from django.urls import resolve
from rest_framework_simplejwt.tokens import AccessToken

from broiler.models import Region
from hr.models import Attendance

CATALOG = Path(settings.BASE_DIR) / "mobile" / "src" / "config" / "catalog.ts"


def dated_registers():
    """(key, path, dateField) of every list the app's generic screen draws with From and To."""
    for block in re.split(r"\n  \{\n", CATALOG.read_text(encoding="utf-8")):
        found = {name: re.search(rf'\b{name}:\s*"([^"]+)"', block)
                 for name in ("key", "path", "dateField")}
        # A native screen draws its own list; the Bird Sales bar has its own parameters.
        if all(found.values()) and "nativeScreen" not in block and "filterOptionsPath" not in block:
            yield tuple(found[name][1] for name in ("key", "path", "dateField"))


class EveryDatedRegisterTests(SimpleTestCase):
    def test_each_has_the_date_column_it_filters_on(self):
        registers = list(dated_registers())
        self.assertGreater(len(registers), 25)
        for key, path, field in registers:
            with self.subTest(register=key):
                view = resolve("/api/v1" + path.split("?")[0]).func.cls
                column = view.queryset.model._meta.get_field(field)
                self.assertIsInstance(column, models.DateField)


class DateRangeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_superuser("boss", password="x")

    def found(self, **params):
        answer = self.client.get("/api/v1/broiler/regions/", params,
                                 HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(answer.status_code, 200, answer.content)
        data = answer.json()["data"]
        return len(data["results"] if isinstance(data, dict) else data)

    def test_a_range_narrows_and_nonsense_does_not(self):
        Region.objects.create(description="East")
        # Region has no date column, so a range on it is ignored rather than failing.
        self.assertEqual(self.found(description__gte="2026-01-01"), 1)
        self.assertEqual(self.found(nothing__lte="2026-01-01"), 1)

    def test_attendance_by_date(self):
        from hr.models import Employee

        employee = Employee.objects.create(full_name="A Kumar")
        for day in (1, 2, 3):
            Attendance.objects.create(employee=employee, date=date(2026, 6, day), status="Present")

        def count(**params):
            answer = self.client.get("/api/v1/hr/attendance/", params,
                                     HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
            data = answer.json()["data"]
            return len(data["results"] if isinstance(data, dict) else data)

        self.assertEqual(count(), 3)
        self.assertEqual(count(date__gte="2026-06-02"), 2)
        self.assertEqual(count(date__gte="2026-06-02", date__lte="2026-06-02"), 1)
        self.assertEqual(count(date__gte="2026-02-30"), 3)
