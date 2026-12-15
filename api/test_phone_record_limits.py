"""The phone's by-number addresses follow the same data limits as the web.

Read a record when any limited place on it is yours; change or delete it only
when all of them are.
"""
from django.core.cache import cache
from django.urls import get_resolver
from rest_framework.test import APIClient

from api.permissions import MatrixPermission
from inventory.models import StockTransfer
from purchase.models import GeneralPurchase, GeneralPurchaseItem, Supplier
from user.tests.test_record_reach import ReachTestCase

#: Views with a record number in the address that do not name a record to hold
#: to the limits, and why.
NO_RECORD_TO_CHECK = {
    # A transfer charge names no place of its own, on the web either.
    "TransferChargeDetailView", "TransferChargeSaveView", "TransferChargePostView",
    "TransferChargeCancelView", "TransferChargeAttachView",
    # The number is a message template or a sent message; neither has a place.
    "SmsTemplateSendView", "SmsMessageRetryView",
    "WhatsappTemplateSendView", "WhatsappHistoryRetryView", "WhatsappHistoryRefreshView",
}


class PhoneLimitTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)


class EveryNumberedViewTests(PhoneLimitTestCase):
    def test_each_one_says_which_record_its_number_names(self):
        def walk(patterns, prefix=""):
            for pattern in patterns:
                path = prefix + str(pattern.pattern)
                if hasattr(pattern, "url_patterns"):
                    yield from walk(pattern.url_patterns, path)
                else:
                    yield path, pattern.callback

        silent, checked = set(), 0
        for path, callback in walk(get_resolver().url_patterns):
            view = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
            if (view is None or not path.startswith("api/v1") or "<int:pk>" not in path
                    or getattr(callback, "actions", None) is not None):
                continue
            if not any(issubclass(p, MatrixPermission)
                       for p in getattr(view, "permission_classes", [])):
                continue
            if view.__name__ in NO_RECORD_TO_CHECK:
                continue
            checked += 1
            if getattr(view, "record_model", None) is None:
                silent.add(view.__name__)
        self.assertGreater(checked, 20)
        self.assertEqual(silent, set())


class StockTransferByNumberTests(PhoneLimitTestCase):
    URL = "/api/v1/inventory/stock-transfers/save/%d"

    def setUp(self):
        super().setUp()
        self.mine = self.transfer("A", "A", "MINE")
        self.others = self.transfer("B", "B", "OTHERS")

    def test_another_places_record_cannot_be_read_changed_or_deleted(self):
        self.limit("branch")
        url = self.URL % self.others.id
        self.assertEqual(self.phone.get(url).status_code, 404)
        self.assertEqual(self.phone.put(url, {}, format="json").status_code, 403)
        response = self.phone.delete(url)
        self.assertEqual(response.status_code, 403)
        self.assertIn("outside your limits", response.content.decode())
        self.assertTrue(StockTransfer.objects.filter(pk=self.others.pk).exists())

    def test_their_own_still_opens(self):
        self.limit("branch")
        self.assertEqual(self.phone.get(self.URL % self.mine.id).status_code, 200)
        self.assertNotEqual(self.phone.put(self.URL % self.mine.id, {},
                                           format="json").status_code, 403)

    def test_no_limit_opens_everything(self):
        self.assertEqual(self.phone.get(self.URL % self.others.id).status_code, 200)


class SharedRecordTests(PhoneLimitTestCase):
    """One line in their store and one in another: read, but do not change."""

    URL = "/api/v1/purchase/general-purchases/save/%d"

    def setUp(self):
        super().setUp()
        supplier = Supplier.objects.create(name="A Supplier")
        GeneralPurchase.objects.bulk_create([GeneralPurchase(
            supplier=supplier, purchase_no="GP-1", date=self.today)])
        self.purchase = GeneralPurchase.objects.get()
        GeneralPurchaseItem.objects.bulk_create([GeneralPurchaseItem(
            purchase=self.purchase, item=self.item,
            farm_warehouse=self.site[side]["store"]) for side in "AB"])
        self.limit("warehouse")

    def test_it_reads_but_does_not_delete(self):
        url = self.URL % self.purchase.id
        self.assertEqual(self.phone.get(url).status_code, 200)
        self.assertEqual(self.phone.delete(url).status_code, 403)
        self.assertTrue(GeneralPurchase.objects.exists())


class ResourceAndOtherAddressTests(PhoneLimitTestCase):
    def test_a_batch_on_another_farm(self):
        self.limit("branch")
        url = "/api/v1/broiler/batches/save/%d"
        self.assertEqual(self.phone.get(url % self.site["B"]["batch"].id).status_code, 404)
        self.assertEqual(self.phone.get(url % self.site["A"]["batch"].id).status_code, 200)

    def test_a_voucher_of_another_office(self):
        from account.models import CompanyProfile, FinancialYear, Voucher

        company = CompanyProfile.get_solo()
        year = FinancialYear.objects.create(
            start_date=self.today.replace(month=1, day=1),
            end_date=self.today.replace(month=12, day=31), is_active=True)
        Voucher.objects.bulk_create([Voucher(
            company=company, financial_year=year, voucher_no="JV-B",
            date=self.today, sector=self.site["B"]["store"])])
        voucher = Voucher.objects.get()
        self.limit("warehouse")
        url = "/api/v1/account/vouchers/%d" % voucher.id
        self.assertEqual(self.phone.get(url + "/full").status_code, 404)
        self.assertEqual(self.phone.post(url + "/cancel", {}, format="json").status_code,
                         403)
