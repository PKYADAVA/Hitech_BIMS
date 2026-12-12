"""The phone's "Add Rearing Charges": the web page's lists, figures and save,
reached with the phone's own rights and data limits."""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.urls import reverse
from rest_framework.test import APIClient

from broiler.models import BroilerBatch, GrowingChargeScheme, GrowingChargeSettlement
from broiler.test_gc_posting_wiring import WiringTestCase

BASE = "/api/v1/broiler/gc-settlements/"


class _AppSetup(WiringTestCase):
    def setUp(self):
        super().setUp()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.scheme = GrowingChargeScheme.objects.create(
            region=self.region, schema_name="S1", is_active=True,
            from_date=date(2026, 1, 1), to_date=date(2026, 12, 31),
            standard_gc_cost=Decimal("7.50"), standard_mortality=Decimal("5"),
            standard_fcr=Decimal("1.55"), standard_avg_weight=Decimal("2.00"),
            chick_cost=Decimal("35"), feed_cost=Decimal("42"),
            std_production_cost=Decimal("86.28"), farmer_admin_cost=Decimal("1"))

    def data(self, response):
        return response.json()["data"]

    def body(self, **over):
        payload = {"batch": self.batch.id, "scheme": self.scheme.id, "gc_date": "2026-06-01",
                   "remarks": "from the app", "other_incentives": 1000, "advance_deductions": 100}
        payload.update(over)
        return payload


class AppRearingChargesTests(_AppSetup):
    def test_lists_and_figures_answer_as_the_web_page_does(self):
        farms = self.data(self.phone.get(BASE + "form/farms"))
        self.assertIn({"id": self.farm.id, "farm_name": "Akbarpur Farm"}, farms)
        batches = self.data(self.phone.get(BASE + "form/batches", {"farm": self.farm.id}))
        self.assertEqual(batches, [{"id": self.batch.id, "batch_name": "AKB-1109-1"}])
        schemes = self.data(self.phone.get(BASE + "form/schemes", {"batch": self.batch.id}))
        self.assertEqual([x["id"] for x in schemes["schemes"]], [self.scheme.id])
        asked = {"batch": self.batch.id, "scheme": self.scheme.id}
        figures = self.data(self.phone.get(BASE + "form/figures", asked))
        self.client.force_login(self.user)
        web = self.client.get(reverse("gc_settlement_autofill"), asked).json()
        self.assertEqual(figures, web)

    def test_saving_closes_the_batch_with_the_same_totals_as_the_web(self):
        response = self.phone.post(BASE + "save", self.body(), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        saved = GrowingChargeSettlement.objects.get()
        self.assertEqual(self.data(response)["code"], saved.settlement_code)
        self.batch.refresh_from_db()
        self.assertTrue(self.batch.is_closed)
        # 1000 incentive, less 1% TDS, less the 100 advance.
        self.assertEqual(saved.total_amount_payable, Decimal("1000.00"))
        self.assertEqual(saved.tds, Decimal("10.00"))
        self.assertEqual(saved.farmer_payable, Decimal("890.00"))
        self.assertEqual((saved.remarks, saved.created_by), ("From The App", self.user))   # the ERP title-cases remarks

    def test_a_second_save_of_the_same_batch_is_refused(self):
        self.phone.post(BASE + "save", self.body(), format="json")
        response = self.phone.post(BASE + "save", self.body(), format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("already settled", str(response.json()))
        self.assertEqual(GrowingChargeSettlement.objects.count(), 1)

    def test_bad_numbers_and_dates_are_refused_and_nothing_is_saved(self):
        for over in ({"other_incentives": "abc"}, {"other_incentives": "NaN"}, {"gc_date": "1-6"},
                     {"scheme": ""}, {"batch": ""}):
            response = self.phone.post(BASE + "save", self.body(**over), format="json")
            self.assertEqual(response.status_code, 400, over)
        self.assertFalse(GrowingChargeSettlement.objects.exists())
        self.batch.refresh_from_db()
        self.assertFalse(self.batch.is_closed)

    def test_someone_without_the_right_gets_nothing(self):
        plain = User.objects.create_user("plain", password="x")
        plain.groups.add(Group.objects.create(name="Nobody"))
        from user.models import GroupTabPermission
        GroupTabPermission.objects.create(group=plain.groups.get(), tab_code="daily_entry_list",
                                          can_view=True)
        self.phone.force_authenticate(plain)
        self.assertEqual(self.phone.get(BASE + "form/farms").status_code, 403)
        self.assertEqual(self.phone.post(BASE + "save", self.body(), format="json").status_code, 403)
        self.assertFalse(GrowingChargeSettlement.objects.exists())

    def test_view_alone_cannot_save(self):
        clerk = User.objects.create_user("clerk", password="x")
        clerk.groups.add(Group.objects.create(name="Lookers"))
        from user.models import GroupTabPermission
        GroupTabPermission.objects.create(group=clerk.groups.get(), tab_code="gc_settlement",
                                          can_view=True)
        self.phone.force_authenticate(clerk)
        self.assertEqual(self.phone.post(BASE + "save", self.body(), format="json").status_code, 403)
        self.assertFalse(GrowingChargeSettlement.objects.exists())


class AppGCPaymentFormTests(_AppSetup):
    """The GC Amount and Trans No the web's payment grid shows, for the phone."""

    FORM = "/api/v1/broiler/gc-payments/form"

    def test_outstanding_is_the_settlement_less_what_has_been_paid(self):
        self.assertEqual(self.phone.post(BASE + "save", self.body(), format="json").status_code, 201)
        answer = self.data(self.phone.get(self.FORM, {"batch": self.batch.id}))
        self.assertEqual(answer["outstanding"], "890.00")
        self.assertTrue(answer["next_no"].startswith("FGP-"), answer)
        self.client.force_login(self.user)
        web = self.client.get(reverse("farmer_gc_payment_gc_amount"), {"batch": self.batch.id})
        self.assertEqual(web.json()["outstanding"], answer["outstanding"])

    def test_a_closed_batch_can_still_be_chosen_for_payment(self):
        self.phone.post(BASE + "save", self.body(), format="json")
        self.batch.refresh_from_db()
        self.assertTrue(self.batch.is_closed)
        rows = self.data(self.phone.get(self.FORM + "/batches", {"farm": self.farm.id}))
        self.assertEqual(rows, [{"id": self.batch.id, "batch_name": self.batch.batch_name}])

    def test_modes_and_accounts_are_the_web_pages_own(self):
        answer = self.data(self.phone.get(self.FORM + "/choices"))
        self.client.force_login(self.user)
        web = self.client.get(reverse("farmer_gc_payment_add")).context
        self.assertEqual(answer["modes"], list(web["payment_modes"]))
        self.assertEqual(answer["mode_map"], json.loads(web["payment_mode_map_json"]))
        self.assertEqual([a["id"] for a in answer["accounts"]], [a.id for a in web["accounts"]])

    def test_without_a_batch_it_gives_the_number_only(self):
        answer = self.data(self.phone.get(self.FORM))
        self.assertEqual(answer["outstanding"], "0.00")

    def test_someone_without_the_right_is_turned_away(self):
        plain = User.objects.create_user("plain2", password="x")
        plain.groups.add(Group.objects.create(name="Nobody2"))
        from user.models import GroupTabPermission
        GroupTabPermission.objects.create(group=plain.groups.get(), tab_code="daily_entry_list",
                                          can_view=True)
        self.phone.force_authenticate(plain)
        self.assertEqual(self.phone.get(self.FORM).status_code, 403)
