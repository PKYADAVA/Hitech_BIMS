"""The Action column of the phone's Delivery Challan and Chick Sale lists:
Print and Share, WhatsApp, and Convert to Chick Sale, held to the web's rules."""
from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from api.tests.test_phone_chick_sale import FORM, ChickSaleTestCase
from hatchery.models import ChickSale, DeliveryChallan, DeliveryChallanItem

CHALLANS = "/api/v1/hatchery/delivery-challans"
SALES = "/api/v1/hatchery/chick-sales"


class ActionTestCase(ChickSaleTestCase):
    def setUp(self):
        super().setUp()
        self.challan = DeliveryChallan.objects.create(
            date=self.today, customer=self.customer, warehouse=self.site["A"]["store"],
            vehicle_no="UP53 9", driver_name="Shyam", shipping_address="Bazar")
        DeliveryChallanItem.objects.create(
            challan=self.challan, item=self.item, quantity=200, price=31)
        self.grant("delivery_challan_list", "view")

    def data(self, path, **params):
        response = self.phone.get(path, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def sale(self, **over):
        response = self.create(**over)
        self.assertEqual(response.status_code, 201, response.content)
        return ChickSale.objects.latest("id")


class PrintTests(ActionTestCase):
    def hatchery_print_tabs(self):
        """The hatchery registers this user may print; other modules' print tabs are not this test's business."""
        listed = self.data("/api/v1/auth/permissions")["print_tabs"]
        return [tab for tab in listed if tab in ("chick_sale_list", "delivery_challan_list")]

    def test_the_sheet_is_the_webs_own_renderer_and_record(self):
        sale = self.sale()
        self.grant("chick_sale_list", "view", "print")
        self.grant("delivery_challan_list", "view", "print")
        for path, renderer, number in (
                (f"{CHALLANS}/print/{self.challan.id}", "renderChallanViewHtml",
                 self.challan.challan_no),
                (f"{SALES}/print/{sale.id}", "renderSaleViewHtml", sale.bill_no)):
            page = self.data(path)
            self.assertIn(f"window['{renderer}']", page["html"])
            self.assertIn("Metro Traders", page["html"])
            self.assertIn(number, page["html"])
            self.assertIn(number.replace("/", "-"), page["name"])
        self.assertEqual(self.hatchery_print_tabs(), ["chick_sale_list", "delivery_challan_list"])

    def test_without_the_print_tick_there_is_no_button_and_no_sheet(self):
        self.assertEqual(self.hatchery_print_tabs(), [])
        response = self.phone.get(f"{CHALLANS}/print/{self.challan.id}")
        self.assertEqual(response.status_code, 403, response.content)

    def test_a_document_outside_the_users_places_is_not_printed(self):
        self.grant("delivery_challan_list", "view", "print")
        self.limit("warehouse", "B")
        cache.clear()
        response = self.phone.get(f"{CHALLANS}/print/{self.challan.id}")
        self.assertEqual(response.status_code, 404, response.content)


class ConvertTests(ActionTestCase):
    def test_the_new_sale_starts_with_the_challans_details(self):
        found = self.data(FORM, from_challan=self.challan.id)["from_challan"]
        self.assertEqual(
            (found["id"], found["customer"], found["vehicle"], found["driver"]),
            (self.challan.id, self.customer.id, "UP53 9", "Shyam"))
        self.assertEqual(found["items"],
                         [{"item": self.item.id, "total_qty": "200.00", "sale_rate": "31.00"}])
        self.assertIsNone(self.data(FORM)["from_challan"])

    def test_a_converted_challan_is_marked_and_not_converted_again(self):
        def listed():
            rows = self.data(f"{CHALLANS}/")
            rows = rows["results"] if isinstance(rows, dict) else rows
            return {r["id"]: r["converted_bill_no"] for r in rows}[self.challan.id]

        self.assertEqual(listed(), "")
        sale = self.sale(delivery_challan=str(self.challan.id))
        self.assertEqual(listed(), sale.bill_no)
        response = self.phone.get(FORM, {"from_challan": self.challan.id})
        self.assertEqual(response.status_code, 400, response.content)

    def test_someone_elses_challan_cannot_be_read_through_the_form(self):
        self.limit("warehouse", "B")
        cache.clear()
        for wanted in (self.challan.id, "x"):
            response = self.phone.get(FORM, {"from_challan": wanted})
            self.assertEqual(response.status_code, 404, wanted)


@override_settings(WHATSAPP_ENABLED=True, WHATSAPP_MOCK=True, SMS_MOCK=True)
class WhatsappTests(ActionTestCase):
    def setUp(self):
        super().setUp()
        # Add on Transaction Send would send any document, whatever its register says.
        self.grant("whatsapp_transaction")

    def test_each_register_follows_its_own_whatsapp_tick(self):
        sale = self.sale()
        wanted = (("dispatch", "delivery_challan_list", self.challan.id),
                  ("sales", "chick_sale_list", sale.id))
        for module, tab, doc in wanted:
            path = f"/api/v1/whatsapp/document/{module}/{doc}"
            self.grant(tab, "view")
            self.assertEqual(self.phone.get(path).status_code, 403, module)
            self.grant(tab, "view", "whatsapp")
            with mock.patch("requests.post", side_effect=AssertionError("no gateway")):
                self.assertEqual(self.data(path)["mobile"], "9000000000", module)
            self.assertIn(module, self.data("/api/v1/auth/permissions")["whatsapp_modules"])

    def test_a_chick_receipt_needs_its_tick_too(self):
        self.grant("chick_sale_receipt_list", "view")
        response = self.phone.get("/api/v1/whatsapp/document/chick_receipt/1")
        self.assertEqual(response.status_code, 403, response.content)
