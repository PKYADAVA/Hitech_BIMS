"""The Disease and Disease Remarks boxes on a Daily Entry.

Names are picked from the Disease master and/or typed, in any mix, and kept as
one tidy comma-separated string. The website sheets, the register and the phone
all read and write that string, so each door is held to the same clean-up.
"""
from django.contrib.auth.models import User
from django.urls import reverse
from rest_framework.test import APIClient

from broiler import test_daily_entry_safety as base
from broiler.models import BroilerDisease, DailyEntry
from broiler.services.entry_diseases import clean_diseases, disease_choices, disease_details


class CleanDiseasesTests(base.TestCase):
    def test_names_are_trimmed_unique_and_comma_separated(self):
        self.assertEqual(clean_diseases("  Coccidiosis ,Newcastle;; coccidiosis\nIBD "),
                         "Coccidiosis, Newcastle, IBD")

    def test_a_list_from_a_multi_select_is_the_same(self):
        self.assertEqual(clean_diseases(["Newcastle", "IBD, Gumboro", "newcastle"]),
                         "Newcastle, IBD, Gumboro")

    def test_nothing_is_nothing(self):
        for empty in (None, "", " , ; ", []):
            self.assertEqual(clean_diseases(empty), "")

    def test_a_long_list_is_cut_at_a_whole_name(self):
        out = clean_diseases([("D%03d" % i) * 3 for i in range(200)])
        self.assertLessEqual(len(out), 500)
        self.assertFalse(out.endswith(","))
        self.assertTrue(out.split(", ")[-1].startswith("D"))

    def test_the_pick_list_is_the_master_without_repeats(self):
        for name in ("Newcastle", "IBD", "newcastle "):
            BroilerDisease.objects.create(disease_code=name, disease_name=name,
                                          symptoms="s", diagnosis="d")
        self.assertEqual(disease_choices(), ["IBD", "Newcastle"])

    def test_the_pick_list_carries_symptoms_and_diagnosis(self):
        BroilerDisease.objects.create(disease_code="N1", disease_name="Newcastle",
                                      symptoms=" twisted neck ", diagnosis="vaccinate")
        BroilerDisease.objects.create(disease_code="N2", disease_name="newcastle",
                                      symptoms="ignored repeat", diagnosis="x")
        self.assertEqual(disease_details(), [
            {"name": "Newcastle", "symptoms": "twisted neck", "diagnosis": "vaccinate"}])


class DailyEntryDiseaseTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)

    def sheet_row(self, ago=5, **extra):
        return {"date": self.day(ago), "batch": self.batch.id, **extra}

    def test_a_sheet_row_keeps_what_was_picked_and_typed(self):
        response = self.add([self.sheet_row(
            diseases="Newcastle,  my own disease ;Newcastle", disease_remarks="  watery droppings ")])
        self.assertEqual(response.status_code, 201, response.content)
        entry = DailyEntry.objects.get()
        self.assertEqual(entry.diseases, "Newcastle, my own disease")
        self.assertEqual(entry.disease_remarks, "watery droppings")

    def test_the_register_returns_both(self):
        self.entry(ago=3, diseases="IBD", disease_remarks="ruffled feathers")
        rows = self.send("get", reverse("daily_entry_api_list")).json()
        self.assertEqual((rows[0]["diseases"], rows[0]["disease_remarks"]), ("IBD", "ruffled feathers"))

    def test_an_edit_can_change_and_clear_them(self):
        entry = self.entry(ago=3, diseases="IBD", disease_remarks="old")
        self.assertEqual(self.change(entry, diseases="Newcastle, IBD", disease_remarks="new").status_code, 200)
        entry.refresh_from_db()
        self.assertEqual((entry.diseases, entry.disease_remarks), ("Newcastle, IBD", "new"))
        self.assertEqual(self.change(entry, diseases="", disease_remarks="").status_code, 200)
        entry.refresh_from_db()
        self.assertEqual((entry.diseases, entry.disease_remarks), ("", ""))

    def test_an_edit_that_says_nothing_about_them_leaves_them(self):
        entry = self.entry(ago=3, diseases="IBD", disease_remarks="keep me")
        self.assertEqual(self.change(entry, mortality=2).status_code, 200)
        entry.refresh_from_db()
        self.assertEqual((entry.diseases, entry.disease_remarks), ("IBD", "keep me"))

    def test_the_sheet_pages_offer_the_master_to_pick_from(self):
        BroilerDisease.objects.create(disease_code="N1", disease_name="Newcastle",
                                      symptoms="twisted neck", diagnosis="vaccinate flock")
        for name in ("daily_entry_add", "daily_entry_single_add"):
            with self.subTest(name):
                page = self.client.get(reverse(name))
                self.assertEqual(page.status_code, 200)
                self.assertContains(page, "Newcastle")
                self.assertContains(page, "twisted neck")
                self.assertContains(page, "vaccinate flock")
                self.assertContains(page, "Disease Remarks")


class PhoneDiseaseTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True)
        self.phone = APIClient()
        self.phone.force_authenticate(User.objects.get(pk=self.client.session["_auth_user_id"]))

    def test_the_phone_saves_and_reads_them(self):
        body = {"supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
                "date": self.day(4), "diseases": "Newcastle; IBD,newcastle",
                "disease_remarks": " isolated one shed "}
        response = self.phone.post("/api/v1/broiler/daily-entries/", body, format="json")
        self.assertEqual(response.status_code, 201, response.content)
        entry = DailyEntry.objects.get()
        self.assertEqual((entry.diseases, entry.disease_remarks), ("Newcastle, IBD", "isolated one shed"))
        row = self.phone.get(f"/api/v1/broiler/daily-entries/{entry.id}/").json()["data"]
        self.assertEqual(row["diseases"], "Newcastle, IBD")

    def test_the_pick_list_needs_daily_entry_not_the_disease_master(self):
        BroilerDisease.objects.create(disease_code="N1", disease_name="Newcastle",
                                      symptoms="twisted neck", diagnosis="vaccinate")
        response = self.phone.get("/api/v1/broiler/daily-entry-diseases")
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()["data"]
        self.assertEqual(data["diseases"], ["Newcastle"])
        self.assertEqual(data["details"], [
            {"name": "Newcastle", "symptoms": "twisted neck", "diagnosis": "vaccinate"}])
