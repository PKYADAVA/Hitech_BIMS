"""The phone's record search: the website's own search, under the phone's rights and data scope."""
from django.core.cache import cache
from rest_framework.test import APIClient

from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

SEARCH = "/api/v1/search"


class PhoneSearchTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def found(self, query, kind=None):
        response = self.phone.get(SEARCH, {"q": query})
        self.assertEqual(response.status_code, 200, response.content)
        return [r for r in response.json()["data"]["records"] if kind in (None, r["kind"])]

    def test_a_record_comes_with_the_id_that_opens_it(self):
        farm = self.found("Farm A", "Farm")[0]   # best match first
        self.assertEqual(farm["id"], self.site["A"]["farm"].id)
        self.assertEqual(farm["title"], "Farm A")
        opened = self.phone.get("/api/v1/broiler/farms/%s/" % farm["id"])
        self.assertEqual(opened.json()["data"]["farm_name"], "Farm A")

    def test_a_branch_or_farm_limit_hides_the_other_sides_records(self):
        for kind in ("branch", "farm"):
            self.limit(kind, "A")
            with self.subTest(limit=kind):
                self.assertEqual([r["title"] for r in self.found("Farm", "Farm")], ["Farm A"])
                self.assertEqual(self.found("B-B", "Batch"), [])

    def test_a_screen_the_user_may_not_view_names_no_records(self):
        GroupTabPermission.objects.filter(group=self.role, tab_code="branch_farm").delete()
        self.assertEqual(self.found("Farm A", "Farm"), [])
        self.assertEqual(self.found("Farmer A", "Farmer"), [])
        self.assertEqual(len(self.found("B-A", "Batch")), 1)

    def test_one_letter_finds_nothing(self):
        self.assertEqual(self.found("F"), [])

    def test_signing_in_is_required(self):
        self.assertEqual(APIClient().get(SEARCH, {"q": "Farm"}).status_code, 401)
