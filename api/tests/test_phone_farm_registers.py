"""The phone's Farm Location & Photos and New Farm Setup Request lists."""
import shutil
import tempfile
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from broiler.models import FarmerFarmSetupRequest, FarmLocationCapture
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

CAPTURES = "/api/v1/broiler/location-captures/"
REQUESTS = "/api/v1/broiler/farmer-farm-setup-requests/"


class FarmRegisterTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.farm = self.site["A"]["farm"]
        FarmLocationCapture.objects.bulk_create([
            FarmLocationCapture(capture_no="C-1", date=self.today, farm=self.farm),
            FarmLocationCapture(capture_no="C-2", date=self.today - timedelta(days=40),
                                farm=self.site["B"]["farm"])])
        FarmerFarmSetupRequest.objects.bulk_create([
            FarmerFarmSetupRequest(request_no="R-%s" % side, branch=self.site[side]["branch"],
                                   farmer_name="Farmer %s" % side, submitted_by=self.user)
            for side in "AB"])

    def rows(self, url, **params):
        response = self.phone.get(url, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def test_captures_answer_the_web_filters(self):
        numbers = lambda **p: [r["capture_no"] for r in self.rows(CAPTURES, **p)]
        self.assertEqual(numbers(), ["C-1", "C-2"])
        self.assertEqual(numbers(from_date=self.today.isoformat()), ["C-1"])
        self.assertEqual(numbers(farm=self.farm.id), ["C-1"])
        self.assertEqual(numbers(branch=self.site["B"]["branch"].id), ["C-2"])
        self.assertEqual(self.rows(CAPTURES)[0]["branch_label"], "Branch A")

    def test_requests_answer_the_branch(self):
        [row] = self.rows(REQUESTS, branch=self.site["B"]["branch"].id)
        self.assertEqual((row["request_no"], row["files"]), ("R-B", []))

    def test_the_filters_offer_what_the_web_does(self):
        for name, boxes in (("location-capture-filters", ["branch", "farm"]),
                            ("setup-request-filters", ["branch"])):
            places = self.phone.get("/api/v1/broiler/" + name).json()["data"]["places"]
            self.assertEqual(sorted(places), boxes)

    def test_a_file_added_to_a_request_shows_on_its_row(self):
        media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, media, True)
        record = FarmerFarmSetupRequest.objects.get(request_no="R-A")
        with self.settings(MEDIA_ROOT=media):
            response = self.phone.post(f"{REQUESTS}{record.id}/attachments", {
                "files": SimpleUploadedFile("slip.jpg", b"\xff\xd8\xff",
                                            content_type="image/jpeg")}, format="multipart")
            self.assertEqual(response.status_code, 201, response.content)
            [row] = self.rows(REQUESTS, search="R-A")
        self.assertEqual([f["label"] for f in row["files"]], ["Attachment"])

    def test_without_edit_only_drafts_and_one_s_own_are_shown(self):
        other = User.objects.create_user("colleague", password="pw")
        theirs = FarmerFarmSetupRequest.objects.get(request_no="R-B")
        theirs.submitted_by, theirs.status = other, FarmerFarmSetupRequest.Status.APPROVED
        FarmerFarmSetupRequest.objects.bulk_update([theirs], ["submitted_by", "status"])
        draft = FarmerFarmSetupRequest.objects.get(request_no="R-A")
        draft.submitted_by = other
        FarmerFarmSetupRequest.objects.bulk_update([draft], ["submitted_by"])
        numbers = lambda: sorted(r["request_no"] for r in self.rows(REQUESTS))
        self.assertEqual(numbers(), ["R-A", "R-B"])

        GroupTabPermission.objects.filter(
            group=self.role, tab_code="farmer_farm_setup_request_list").update(can_edit=False)
        cache.clear()
        self.assertEqual(numbers(), ["R-A"])
        self.assertEqual(self.phone.get(f"{REQUESTS}{theirs.id}/").status_code, 404)
        self.assertEqual(self.phone.get(f"{REQUESTS}{theirs.id}/attachments").status_code, 404)

    def test_another_branch_s_request_is_not_reached(self):
        self.limit("branch")
        cache.clear()
        other = FarmerFarmSetupRequest.objects.get(request_no="R-B")
        self.assertEqual(self.phone.get(f"{REQUESTS}{other.id}/attachments").status_code, 404)
