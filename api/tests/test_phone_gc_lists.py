"""The phone's two Farmer GC lists: the web columns, filters, files and data limits."""
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from account.models import ChartOfAccount
from broiler.models import (FarmerGCPayment, FarmerGCPaymentLine,
                            GrowingChargeSettlement)
from user.models import GroupTabPermission
from user.services import mobile_access
from user.tests.test_record_reach import ReachTestCase

SETTLEMENTS = "/api/v1/broiler/gc-settlements/"
PAYMENTS = "/api/v1/broiler/gc-payments/"


class GCListTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.account = ChartOfAccount.objects.get_or_create(
            code="1002", defaults={"description": "Bank", "type": "Asset"})[0]
        self.settlements = {side: self.settle(side) for side in "AB"}
        self.payments = {side: self.pay(side) for side in "AB"}

    def settle(self, side):
        site = self.site[side]
        return GrowingChargeSettlement.objects.create(
            batch=site["batch"], farm=site["farm"], gc_date=self.today, grade=side,
            farmer_payable=Decimal("1000"))

    def pay(self, *sides):
        payment = FarmerGCPayment.objects.create(date=self.today)
        for side in sides:
            FarmerGCPaymentLine.objects.create(
                payment=payment, farm=self.site[side]["farm"], batch=self.site[side]["batch"],
                amount=Decimal("250"), mode="Cash", pay_account=self.account,
                reference_no="REF-%s" % side)
        return payment

    def rows(self, url, **params):
        response = self.phone.get(url, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def ids(self, url, **params):
        return {row["id"] for row in self.rows(url, **params)}


class SettlementListTests(GCListTestCase):
    def test_a_row_carries_the_web_columns(self):
        row = next(r for r in self.rows(SETTLEMENTS) if r["id"] == self.settlements["A"].id)
        self.assertIn("Farm A", row["farm_label"])
        self.assertIn("B-A", row["batch_label"])
        self.assertEqual(row["start_date"], self.site["A"]["batch"].start_date.isoformat())
        self.assertEqual(row["closed_date"], self.today.isoformat())
        self.assertEqual(row["files"], [])

    def test_dates_branch_and_search_are_answered_by_the_server(self):
        a, b = self.settlements["A"].id, self.settlements["B"].id
        tomorrow = (self.today + timedelta(days=1)).isoformat()
        self.assertEqual(self.ids(SETTLEMENTS, from_date=tomorrow), set())
        self.assertEqual(self.ids(SETTLEMENTS, branch=self.site["B"]["branch"].id), {b})
        self.assertEqual(self.ids(SETTLEMENTS, search="B-A"), {a})

    def test_only_the_users_own_places_are_listed_or_opened(self):
        for kind in ("branch", "farm"):
            self.limit(kind, "A")
            cache.clear()
            self.assertEqual(self.ids(SETTLEMENTS), {self.settlements["A"].id}, kind)
            other = f"{SETTLEMENTS}{self.settlements['B'].id}/"
            self.assertEqual(self.phone.get(other).status_code, 404, kind)
            self.assertEqual(self.phone.get(f"{other}attachments").status_code, 404, kind)

    def test_the_filter_offers_years_and_branches(self):
        data = self.rows("/api/v1/broiler/gc-settlement-filters")
        self.assertIn("years", data)
        self.assertIn({"id": self.site["A"]["branch"].id, "name": "Branch A"},
                      data["places"]["branch"])


class PaymentListTests(GCListTestCase):
    def test_a_voucher_sums_up_its_lines(self):
        both = self.pay("A", "B")
        rows = {r["id"]: r for r in self.rows(PAYMENTS)}
        one, many = rows[self.payments["A"].id], rows[both.id]
        self.assertEqual((one["farm_summary"], one["reference_summary"]), ("Farm A", "REF-A"))
        self.assertEqual((many["farm_summary"], many["reference_summary"]),
                         ("Multiple", "Multiple"))
        self.assertEqual((many["mode_summary"], many["pay_type_summary"]), ("Cash", "GC Pay"))
        self.assertEqual(many["method_summary"], self.account.description)
        self.assertEqual(Decimal(many["total_amount"]), Decimal("500"))
        self.assertEqual(many["files"], [])

    def test_a_voucher_with_two_lines_is_listed_once_under_its_branch_and_search(self):
        both = self.pay("A", "A")
        for params in ({"branch": self.site["A"]["branch"].id}, {"search": "REF-A"}):
            listed = [r["id"] for r in self.rows(PAYMENTS, **params)]
            self.assertEqual(sorted(listed), sorted([self.payments["A"].id, both.id]), params)

    def test_only_the_users_own_farms_are_listed(self):
        self.limit("farm", "A")
        cache.clear()
        self.assertEqual(self.ids(PAYMENTS), {self.payments["A"].id})

    def test_the_filter_offers_branches(self):
        data = self.rows("/api/v1/broiler/gc-payment-filters")
        self.assertEqual({p["name"] for p in data["places"]["branch"]}, {"Branch A", "Branch B"})


class GCFileTests(GCListTestCase):
    def setUp(self):
        super().setUp()
        self.media = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.media, True)

    def targets(self):
        return (("gc_settlement", SETTLEMENTS, self.settlements["A"]),
                ("farmer_gc_payment", PAYMENTS, self.payments["A"]))

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code=tab, **{"can_%s" % a: True for a in actions})
        cache.clear()

    def upload(self, url):
        return self.phone.post(url, {"files": SimpleUploadedFile(
            "slip.jpg", b"\xff\xd8\xff", content_type="image/jpeg")}, format="multipart")

    def test_a_file_is_added_and_shows_on_the_row(self):
        for tab, url, record in self.targets():
            self.grant(tab, "view", "add", "upload")
            with self.settings(MEDIA_ROOT=self.media):
                response = self.upload(f"{url}{record.id}/attachments")
                self.assertEqual(response.status_code, 201, response.content)
                row = next(r for r in self.rows(url) if r["id"] == record.id)
                self.assertEqual(len(row["files"]), 1, tab)

    def test_without_add_it_is_refused(self):
        for tab, url, record in self.targets():
            self.grant(tab, "view")
            self.assertEqual(self.upload(f"{url}{record.id}/attachments").status_code, 403, tab)
            self.assertEqual(record.attachments.count(), 0, tab)

    def test_both_screens_offer_upload_on_mobile_access(self):
        for tab, _, _ in self.targets():
            self.assertIn("upload", mobile_access.screen_actions(tab), tab)
