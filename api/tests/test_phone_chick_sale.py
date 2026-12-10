"""The phone's Chick Sale screen: one save for the whole document, and the
lookups its form is filled from."""
from decimal import Decimal

from django.core.cache import cache
from rest_framework.test import APIClient

from hatchery.models import ChickSale, DeliveryChallan
from sales.models import Customer
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

SAVE = "/api/v1/hatchery/chick-sales/save"
FORM = "/api/v1/hatchery/chick-sale-form"


class ChickSaleTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.customer = Customer.objects.create(
            name="Metro Traders", contact_type="Customer", address="Bazar", mobile="9000000000")
        self.grant("chick_sale_list", "view", "add", "edit")

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code=tab, **{"can_%s" % a: True for a in actions})
        cache.clear()

    def line(self, **over):
        return dict({
            "item": str(self.item.id), "farm": "Rampur Farm", "total_qty": "1000",
            "mortality": "10", "culls": "5", "sale_qty": "985", "discount_percent": "2",
            "discount_amount": "0", "discount_basis": "line", "free_qty": "19",
            "net_qty": "966", "sale_rate": "30", "tax_percent": "0",
        }, **over)

    def payload(self, side="A", **over):
        data = {
            "date": self.today.isoformat(), "warehouse": str(self.site[side]["store"].id),
            "customer": str(self.customer.id), "delivery_challan": "",
            "shipping_address": "Bazar", "vehicle": "UP53 1", "driver": "Ram",
            "freight_type": "Include in Bill", "payment_mode": "pay_later",
            "pay_account": "", "freight_account": "", "freight_amount": "500",
            "terms": "", "remarks": "Morning load", "items": [self.line()],
        }
        data.update(over)
        return data

    def create(self, **over):
        return self.phone.post(SAVE, self.payload(**over), format="json")


class SaveTests(ChickSaleTestCase):
    def test_the_whole_sale_is_saved_and_reads_back(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.content)
        sale = ChickSale.objects.get()
        self.assertEqual(sale.warehouse, self.site["A"]["store"])
        self.assertEqual(sale.final_amount, Decimal("29480"))
        saved = self.phone.get(f"{SAVE}/{sale.id}").json()["data"]
        self.assertEqual(saved["bill_no"], sale.bill_no)
        self.assertEqual(saved["freight_type"], "Include in Bill")
        self.assertEqual(Decimal(saved["profit_amount"]), sale.profit_amount)
        self.assertEqual(saved["items"][0]["farm"], "Rampur Farm")
        self.assertEqual(Decimal(saved["items"][0]["free_qty"]), Decimal("19"))

    def test_an_edit_replaces_the_lines_and_keeps_the_challan(self):
        challan = DeliveryChallan.objects.create(
            date=self.today, customer=self.customer, warehouse=self.site["A"]["store"])
        self.assertEqual(self.create(delivery_challan=str(challan.id)).status_code, 201)
        sale = ChickSale.objects.get()
        saved = self.phone.get(f"{SAVE}/{sale.id}").json()["data"]
        self.assertEqual(saved["dc_no"], challan.challan_no)
        response = self.phone.put(
            f"{SAVE}/{sale.id}",
            self.payload(delivery_challan=saved["delivery_challan"],
                         items=[self.line(), self.line(farm="")]),
            format="json")
        self.assertEqual(response.status_code, 200, response.content)
        sale.refresh_from_db()
        self.assertEqual(sale.delivery_challan, challan)
        self.assertEqual(sale.items.count(), 2)
        # The same challan cannot become a second sale.
        again = self.create(delivery_challan=str(challan.id))
        self.assertGreaterEqual(again.status_code, 400)
        self.assertEqual(ChickSale.objects.count(), 1)

    def test_a_sale_without_items_is_refused_and_changes_nothing(self):
        self.assertEqual(self.create(items=[]).status_code, 400)
        self.assertEqual(ChickSale.objects.count(), 0)
        self.create()
        sale = ChickSale.objects.get()
        for items in ([], [{"item": ""}]):
            response = self.phone.put(
                f"{SAVE}/{sale.id}", self.payload(items=items), format="json")
            self.assertEqual(response.status_code, 400, items)
        self.assertEqual(sale.items.count(), 1)

    def test_a_refused_line_leaves_nothing_behind(self):
        response = self.create(items=[self.line(), self.line(item="999999")])
        self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual(ChickSale.objects.count(), 0)

    def test_someone_elses_stock_point_is_refused(self):
        self.limit("warehouse", "A")
        cache.clear()
        response = self.phone.post(SAVE, self.payload(side="B"), format="json")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(ChickSale.objects.count(), 0)
        self.assertEqual(self.create().status_code, 201)

    def test_saving_needs_the_right(self):
        self.grant("chick_sale_list", "view")
        self.assertEqual(self.create().status_code, 403)
        self.assertEqual(ChickSale.objects.count(), 0)


class FormDataTests(ChickSaleTestCase):
    def form(self, **params):
        response = self.phone.get(FORM, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def test_it_carries_what_the_web_form_is_rendered_with(self):
        data = self.form()
        self.assertTrue(data["next_bill_no"].startswith("CS-"))
        self.assertIn("Metro Traders", [c["name"] for c in data["customers"]])
        self.assertIn(self.item.id, [i["id"] for i in data["items"]])
        self.assertTrue(data["warehouses"])
        for key in ("pay_accounts", "accounts", "terms", "states"):
            self.assertIn(key, data)

    def test_stock_points_and_records_keep_to_the_users_places(self):
        self.create()
        sale = ChickSale.objects.get()
        self.assertEqual(self.form(record=sale.id)["next_bill_no"], "")
        self.limit("warehouse", "B")
        cache.clear()
        self.assertEqual([w["id"] for w in self.form()["warehouses"]],
                         [self.site["B"]["store"].id])
        self.assertEqual(self.phone.get(FORM, {"record": sale.id}).status_code, 404)

    def test_without_the_screen_there_is_nothing(self):
        self.grant("chick_sale_list")
        self.assertEqual(self.phone.get(FORM).status_code, 403)
