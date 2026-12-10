"""The phone's Delivery Challan screen: one save for the whole document, and
the lookups its form is filled from."""
from decimal import Decimal

from django.core.cache import cache
from rest_framework.test import APIClient

from hatchery.models import DeliveryChallan
from sales.models import Customer, CustomerShippingAddress
from user.models import GroupTabPermission
from user.tests.test_record_reach import ReachTestCase

SAVE = "/api/v1/hatchery/delivery-challans/save"
FORM = "/api/v1/hatchery/delivery-challan-form"


class ChallanTestCase(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        self.customer = Customer.objects.create(
            name="Metro Traders", contact_type="Customer", address="Bazar", mobile="9000000000")
        self.grant("delivery_challan_list", "view", "add", "edit")

    def grant(self, tab, *actions):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        GroupTabPermission.objects.create(
            group=self.role, tab_code=tab, **{"can_%s" % a: True for a in actions})
        cache.clear()

    def payload(self, side="A", **over):
        data = {
            "date": self.today.isoformat(), "warehouse": str(self.site[side]["store"].id),
            "customer": str(self.customer.id), "shipping_address": "Bazar",
            "place_of_supply": "Gorakhpur", "transport_mode": "Road", "vehicle_no": "UP53 1",
            "driver_name": "Ram", "driver_mobile": "9", "transporter_name": "",
            "transport_document_no": "", "transport_document_date": "",
            "eway_bill_no": "", "eway_bill_date": "", "overall_discount": "100",
            "terms": "", "print_price_details": False,
            "items": [{"item": str(self.item.id), "packing_size": "100", "units": "20",
                       "quantity": "2000", "unit": "Nos", "price": "50",
                       "discount_percent": "0", "discount_amount": "0",
                       "discount_basis": "line", "tax_percent": "0"}],
        }
        data.update(over)
        return data

    def create(self, **over):
        return self.phone.post(SAVE, self.payload(**over), format="json")


class SaveTests(ChallanTestCase):
    def test_the_whole_challan_is_saved_and_reads_back(self):
        response = self.create()
        self.assertEqual(response.status_code, 201, response.content)
        challan = DeliveryChallan.objects.get()
        self.assertEqual(challan.warehouse, self.site["A"]["store"])
        self.assertEqual(challan.grand_total(), Decimal("99900"))
        saved = self.phone.get(f"{SAVE}/{challan.id}").json()["data"]
        self.assertEqual(saved["warehouse"], str(self.site["A"]["store"].id))
        self.assertEqual(saved["print_price_details"], False)
        self.assertEqual(len(saved["items"]), 1)

    def test_stock_point_and_shipping_address_may_be_left_out_as_on_the_web(self):
        response = self.create(warehouse="", shipping_address="")
        self.assertEqual(response.status_code, 201, response.content)
        challan = DeliveryChallan.objects.get()
        self.assertIsNone(challan.warehouse)
        self.assertEqual(challan.shipping_address, "")

    def test_an_edit_replaces_the_lines(self):
        self.create()
        challan = DeliveryChallan.objects.get()
        line = self.payload()["items"][0]
        response = self.phone.put(
            f"{SAVE}/{challan.id}",
            self.payload(items=[dict(line, quantity="10"), dict(line, quantity="20")]),
            format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(challan.total_quantity(), Decimal("30"))

    def test_a_challan_without_items_is_refused_and_changes_nothing(self):
        self.assertEqual(self.create(items=[]).status_code, 400)
        self.assertEqual(DeliveryChallan.objects.count(), 0)
        self.create()
        challan = DeliveryChallan.objects.get()
        for items in ([], [{"item": ""}]):
            response = self.phone.put(
                f"{SAVE}/{challan.id}", self.payload(items=items), format="json")
            self.assertEqual(response.status_code, 400, items)
        self.assertEqual(challan.items.count(), 1)

    def test_a_refused_line_leaves_nothing_behind(self):
        line = self.payload()["items"][0]
        response = self.create(items=[line, dict(line, item="999999")])
        self.assertGreaterEqual(response.status_code, 400)
        self.assertEqual(DeliveryChallan.objects.count(), 0)

    def test_someone_elses_stock_point_is_refused(self):
        self.limit("warehouse", "A")
        cache.clear()
        response = self.phone.post(SAVE, self.payload(side="B"), format="json")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(DeliveryChallan.objects.count(), 0)
        self.assertEqual(self.create().status_code, 201)

    def test_saving_needs_the_right(self):
        self.grant("delivery_challan_list", "view")
        self.assertEqual(self.create().status_code, 403)
        self.assertEqual(DeliveryChallan.objects.count(), 0)


class FormDataTests(ChallanTestCase):
    def form(self, **params):
        response = self.phone.get(FORM, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def test_it_carries_what_the_web_form_is_rendered_with(self):
        data = self.form()
        self.assertTrue(data["next_challan_no"].startswith("HF/DC/"))
        self.assertIn("Metro Traders", [c["name"] for c in data["customers"]])
        self.assertIn(self.item.id, [i["id"] for i in data["items"]])
        self.assertTrue(data["warehouses"])
        self.assertIn("Uttar Pradesh", data["states"])

    def test_stock_points_and_records_keep_to_the_users_places(self):
        self.create()
        challan = DeliveryChallan.objects.get()
        self.assertEqual(self.form(record=challan.id)["next_challan_no"], "")
        self.limit("warehouse", "B")
        cache.clear()
        self.assertEqual([w["id"] for w in self.form()["warehouses"]],
                         [self.site["B"]["store"].id])
        self.assertEqual(self.phone.get(FORM, {"record": challan.id}).status_code, 404)

    def test_without_the_screen_there_is_nothing(self):
        self.grant("delivery_challan_list")
        self.assertEqual(self.phone.get(FORM).status_code, 403)


class AddressTests(ChallanTestCase):
    def address(self, **over):
        return dict({"label": "Yard", "address": "Yard", "contact_person": "", "mobile": "",
                     "is_default": True}, **over)

    def test_adding_one_needs_customer_rights_and_keeps_one_default(self):
        url = f"{FORM}/addresses/{self.customer.id}"
        self.grant("customer", "view")
        self.assertEqual(self.phone.post(url, self.address(), format="json").status_code, 403)
        self.grant("customer", "view", "add", "edit")
        first = self.phone.post(url, self.address(), format="json")
        self.assertEqual(first.status_code, 201, first.content)
        second = self.phone.post(url, self.address(label="Shop", address="Shop"), format="json")
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(
            list(CustomerShippingAddress.objects.filter(is_default=True)
                 .values_list("address", flat=True)), ["Shop"])
        edited = self.phone.put(
            f"{url}/{first.json()['data']['id']}", self.address(address="Back Yard"),
            format="json")
        self.assertEqual(edited.status_code, 200, edited.content)
        listed = self.phone.get(
            "/api/v1/sales/shipping-addresses/", {"customer": self.customer.id})
        self.assertEqual(sorted(a["address"] for a in listed.json()["data"]),
                         ["Back Yard", "Shop"])
