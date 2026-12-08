"""The phone's Daily Entries and Medicine & Vaccine lists: filters and files."""
import shutil
import tempfile
from datetime import timedelta

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from broiler.models import BroilerBatch, DailyEntry, MedicineVaccineEntry
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

DAILY = "/api/v1/broiler/daily-entries/"
MEDICINE = "/api/v1/broiler/medicine-vaccine-entries/"


class EntryListTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)
        self.farm = self.site["A"]["farm"]
        self.open = self.site["A"]["batch"]
        self.closed = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B-old",
            start_date=self.today - timedelta(days=90), end_date=self.today - timedelta(days=50))
        self.now = self.entry(DailyEntry, "DE-1", self.open, self.today)
        self.old = self.entry(DailyEntry, "DE-2", self.closed, self.today - timedelta(days=60))
        self.dose = self.entry(MedicineVaccineEntry, "MV-1", self.open, self.today, item=self.item)

    def entry(self, model, number, batch, on, **extra):
        # bulk_create: stock chains are not what is tested here.
        model.objects.bulk_create([model(
            entry_no=number, date=on, farm=batch.broiler_farm, batch=batch,
            supervisor=batch.broiler_farm.supervisor, **extra)])
        return model.objects.get(entry_no=number)

    def ids(self, url, **params):
        response = self.phone.get(url, params)
        self.assertEqual(response.status_code, 200, response.content)
        return {row["id"] for row in response.json()["data"]}

    def test_the_web_filters_are_answered_by_the_server(self):
        self.assertEqual(self.ids(DAILY, status="Active"), {self.now.id})
        self.assertEqual(self.ids(DAILY, status="Inactive"), {self.old.id})
        self.assertEqual(self.ids(DAILY, branch=self.farm.branch_id), {self.now.id, self.old.id})
        self.assertEqual(self.ids(DAILY, farm=self.site["B"]["farm"].id), set())
        self.assertEqual(self.ids(DAILY, from_date=self.today.isoformat()), {self.now.id})
        self.assertEqual(self.ids(DAILY, search="DE-2"), {self.old.id})
        self.assertEqual(self.ids(MEDICINE, status="Inactive"), set())
        self.assertEqual(self.ids(MEDICINE, branch=self.farm.branch_id), {self.dose.id})

    def test_the_filter_offers_status_farm_and_branch(self):
        for name in ("daily-entry-filters", "medicine-entry-filters"):
            places = self.phone.get("/api/v1/broiler/" + name).json()["data"]["places"]
            self.assertEqual(sorted(places), ["branch", "farm", "status"])

    def test_a_file_added_shows_on_the_row(self):
        for url, record in ((DAILY, self.now), (MEDICINE, self.dose)):
            with self.settings(MEDIA_ROOT=self.media):
                response = self.phone.post(f"{url}{record.id}/attachments", {
                    "files": SimpleUploadedFile("slip.jpg", b"\xff\xd8\xff",
                                                content_type="image/jpeg")}, format="multipart")
                self.assertEqual(response.status_code, 201, response.content)
                rows = self.phone.get(url).json()["data"]
                [row] = [r for r in rows if r["id"] == record.id]
                self.assertEqual([f["label"] for f in row["files"]], ["Attachment"])

    def test_both_screens_offer_upload_on_mobile_access(self):
        for tab in ("daily_entry_list", "medicine_entry_list"):
            self.assertIn("upload", mobile_access.screen_actions(tab))
