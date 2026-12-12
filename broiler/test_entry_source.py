"""The Daily Entry registers say whether an entry came from the web or the app."""
import datetime

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from alerts.entry_source import entry_sources, source_of
from alerts.models import AuditLog
from broiler.models import (Branch, BroilerBatch, BroilerFarm, DailyEntry, Farmer, Region,
                            Supervisor)

CHROME = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/150 Safari/537.36"
ANDROID_BROWSER = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/150 Mobile Safari/537.36"


class SourceOfTests(TestCase):
    def test_the_app_and_a_browser_are_told_apart(self):
        self.assertEqual(source_of("okhttp/4.12.0"), "Mobile")
        self.assertEqual(source_of("HitechBIMS/11 CFNetwork/1490 Darwin/23"), "Mobile")
        self.assertEqual(source_of(CHROME), "Web")

    def test_the_website_in_a_phone_browser_is_still_web(self):
        self.assertEqual(source_of(ANDROID_BROWSER), "Web")

    def test_nothing_is_guessed(self):
        for agent in ("", None, "python-requests/2.31", "curl/8"):
            self.assertEqual(source_of(agent), "", agent)


class RegisterTests(TestCase):
    def setUp(self):
        self.boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(self.boss)
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="North", region=region, prefix="NTH")
        self.supervisor = Supervisor.objects.create(name="Ramesh", branch=branch)
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=self.supervisor,
            farmer=Farmer.objects.create(farmer_name="Suresh"), region="East", line="L1",
            farm_name="Green", farm_capacity=5000)
        BroilerBatch.objects.create(broiler_farm=self.farm, start_date=datetime.date(2026, 7, 1))

    def entry(self, day, agent):
        row = DailyEntry.objects.create(
            farm=self.farm, supervisor=self.supervisor, date=datetime.date(2026, 12, day))
        # Saved outside a request here, so give the create record its sender.
        AuditLog.objects.filter(model_name="broiler.DailyEntry", object_id=str(row.pk)).update(
            user_agent=agent)
        return row

    def test_the_create_record_is_what_is_read(self):
        row = self.entry(1, "")
        self.assertTrue(AuditLog.objects.filter(
            model_name="broiler.DailyEntry", action="create", object_id=str(row.pk)).exists())

    def test_list_and_single_fetch_carry_the_source(self):
        web, app, unknown = self.entry(1, CHROME), self.entry(2, "okhttp/4.12.0"), self.entry(3, "")
        url = reverse("daily_entry_api_list")
        rows = {r["id"]: r["entered_from"] for r in self.client.get(url).json()}
        self.assertEqual(rows, {web.pk: "Web", app.pk: "Mobile", unknown.pk: ""})
        one = self.client.get("%s%d/" % (url, app.pk)).json()
        self.assertEqual(one["entered_from"], "Mobile")

    def test_a_later_edit_does_not_change_where_it_was_entered(self):
        row = self.entry(1, "okhttp/4.12.0")
        AuditLog.objects.create(event_type="x", action="update", model_name="broiler.DailyEntry",
                                object_id=str(row.pk), user_agent=CHROME)
        self.assertEqual(entry_sources(DailyEntry, [row.pk]), {row.pk: "Mobile"})

    def test_both_registers_show_the_column(self):
        for name in ("daily_entry_list", "daily_entry_single_list"):
            response = self.client.get(reverse(name))
            self.assertContains(response, "<th>Entered From</th>")
            self.assertContains(response, "enteredFromCell(r)")

    def test_an_entry_sent_by_the_app_is_recorded_as_mobile(self):
        """The whole path: the app's request, the audit row it writes, the register."""
        phone = APIClient()
        phone.force_authenticate(self.boss)
        response = phone.post("/api/v1/broiler/daily-entries/", {
            "date": "2026-07-10", "supervisor": self.supervisor.id, "farm": self.farm.id,
            "mortality": 3, "culls": 1, "avg_weight_gms": "850.00"},
            format="json", HTTP_USER_AGENT="okhttp/4.12.0")
        self.assertEqual(response.status_code, 201, response.content)
        entry = DailyEntry.objects.get()
        self.assertEqual(entry_sources(DailyEntry, [entry.pk]), {entry.pk: "Mobile"})
