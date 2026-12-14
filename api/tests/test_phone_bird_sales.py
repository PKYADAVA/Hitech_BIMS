"""The phone's Bird Sales list: its WhatsApp button and its filters, held to the web's rules."""
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase, override_settings
from rest_framework_simplejwt.tokens import AccessToken

from broiler.models import BirdSale
from notification.models import WhatsappMessage, WhatsappTemplate
from notification.tests import test_doc_sources as _sources
from user.models import GroupTabPermission


@override_settings(WHATSAPP_ENABLED=True, WHATSAPP_MOCK=True, SMS_MOCK=True)
class PhoneWhatsappTests(TestCase):
    def setUp(self):
        # The sender is shared and kept until the saved settings change, so one
        # built by an earlier test would ignore the settings asked for above.
        fresh = mock.patch("notification.services.whatsapp_service._default_service", None)
        fresh.start()
        self.addCleanup(fresh.stop)
        # The same farm, customer and sale the register's own button tests build.
        _sources.SourceRowTests.setUp(self)
        self.farmer_sale = BirdSale.objects.create(
            farm=self.farm, batch=self.batch, date=self.today, sale_type="farmer",
            farmer=self.farmer, birds=1, net_weight=Decimal("2"), rate=Decimal("90"),
            amount=Decimal("180"))
        self.template = WhatsappTemplate.objects.create(
            key="broiler.bird_sale", module="broiler", transaction="broiler_sale",
            name="Bird Sale", template_name="bird_sale_msg", language="en",
            parameter_map=["CustomerName", "Amount"], is_active=True)
        self.user = User.objects.create_user("seller", password="x")
        self.group = Group.objects.create(name="Sellers")
        self.user.groups.add(self.group)

    _till = _sources.SourceRowTests._till

    def grant(self, **flags):
        GroupTabPermission.objects.update_or_create(
            group=self.group, tab_code="bird_sale_list", defaults=flags)

    def headers(self):
        return {"HTTP_AUTHORIZATION": f"Bearer {AccessToken.for_user(self.user)}"}

    def path(self, sale=None, module="bird_sale"):
        return f"/api/v1/whatsapp/document/{module}/{(sale or self.sale).pk}"

    def preview(self, **kwargs):
        return self.client.get(self.path(**kwargs), **self.headers())

    def send(self, sale=None, **body):
        return self.client.post(self.path(sale), {"template_id": self.template.pk, **body},
                                content_type="application/json", **self.headers())

    def permissions(self):
        return self.client.get("/api/v1/auth/permissions", **self.headers()).json()["data"]

    def test_the_tick_offers_the_button_and_shows_the_message(self):
        self.grant(can_view=True, can_whatsapp=True)
        self.assertIn("bird_sale", self.permissions()["whatsapp_modules"])
        answer = self.preview()
        self.assertEqual(answer.status_code, 200)
        data = answer.json()["data"]
        self.assertEqual(data["mobile"], "9876500001")
        self.assertEqual(data["templates"][0]["params"][0], {"name": "CustomerName", "value": "Sadar Traders"})

    def test_sending_is_logged_once_and_a_repeat_is_asked_about(self):
        self.grant(can_view=True, can_whatsapp=True)
        with mock.patch("requests.post", side_effect=AssertionError("must not reach the gateway")):
            first = self.send().json()["data"]
            again = self.send().json()["data"]
        self.assertTrue(first["success"], first)
        self.assertTrue(again["duplicate"], again)
        log = WhatsappMessage.objects.get()
        self.assertEqual((log.document_no, log.mobile, log.sent_by), (self.sale.sale_no, "9876500001", self.user))

    def test_without_the_tick_there_is_no_button_and_no_send(self):
        self.grant(can_view=True, can_whatsapp=False)
        self.assertNotIn("bird_sale", self.permissions()["whatsapp_modules"])
        self.assertEqual(self.preview().status_code, 403)
        self.assertEqual(self.send().status_code, 403)
        self.assertFalse(WhatsappMessage.objects.exists())

    def test_a_farmers_lifting_has_nobody_to_send_to(self):
        self.grant(can_view=True, can_whatsapp=True)
        self.assertEqual(self.send(self.farmer_sale).status_code, 404)
        self.assertFalse(WhatsappMessage.objects.exists())

    def test_the_body_cannot_name_another_document(self):
        self.grant(can_view=True, can_whatsapp=True)
        self.send(self.farmer_sale, doc_id=self.sale.pk, module="bird_sale")
        self.assertFalse(WhatsappMessage.objects.exists())

    def test_no_sign_in_no_message(self):
        self.assertEqual(self.client.get(self.path()).status_code, 401)


class PhoneBirdSaleFilterTests(TestCase):
    """The phone's Bird Sales filter is answered by the server, over every sale."""

    def setUp(self):
        _sources.SourceRowTests.setUp(self)
        self.user = User.objects.create_superuser("boss", password="x")

    _till = _sources.SourceRowTests._till

    def get(self, path, **params):
        answer = self.client.get(path, params, HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.user)}")
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["data"]

    def found(self, **params):
        data = self.get("/api/v1/broiler/bird-sales/", **params)
        rows = data["results"] if isinstance(data, dict) else data
        return [r["id"] for r in rows]

    def test_dates_branch_and_search_narrow_the_register(self):
        today, branch = str(self.today), self.farm.branch_id
        self.assertEqual(self.found(from_date=today, to_date=today, branch=branch), [self.sale.id])
        self.assertEqual(self.found(from_date="2001-01-01", to_date="2001-01-31"), [])
        self.assertEqual(self.found(branch=branch + 999), [])
        self.assertEqual(self.found(search="no-such-vehicle"), [])
        # An unreadable date filters nothing, as on the website.
        self.assertEqual(self.found(from_date="2026-02-30"), [self.sale.id])

    def test_the_filter_offers_the_branches(self):
        data = self.get("/api/v1/broiler/bird-sale-filters")
        self.assertEqual(data["places"], {"branch": [{"id": self.farm.branch_id, "name": "Akbarpur"}]})
        self.assertIsInstance(data["years"], list)
