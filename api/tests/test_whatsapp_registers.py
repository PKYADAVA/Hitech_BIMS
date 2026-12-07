"""WhatsApp Templates and History on the phone API.

They were web pages the phone opened in a browser; they are native, read-only lists now. The raw
gateway reply and the sanitised request context stay on the server, and the registers must answer
to their own web tabs.
"""
from django.contrib.auth import get_user_model
from django.test import TestCase

from api.permissions import MODEL_TABS
from notification.models import WhatsappMessage, WhatsappTemplate
from user.services import mobile_access

PATHS = {
    "whatsapp/templates": ("notification.WhatsappTemplate", "whatsapp_templates"),
    "whatsapp/messages": ("notification.WhatsappMessage", "whatsapp_history"),
}


def rows(resp):
    body = resp.json()
    data = body.get("data", body) if isinstance(body, dict) else body
    if isinstance(data, dict):
        data = data.get("results", data)
    return data


class Base(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("waadmin", "w@x.com", "Str0ngPass!")
        self.client.force_login(self.admin)
        self.template = WhatsappTemplate.objects.create(
            key="sales.payment_receipt", module="sales", name="Payment receipt",
            template_name="payment_receipt")
        self.message = WhatsappMessage.objects.create(
            party_name="Ravi Traders", mobile="9876543210", module="sales", document_no="RCT-1",
            template=self.template, template_name="payment_receipt", status="delivered",
            gateway_response={"secret": "gateway-reply-xyz"}, api_request={"ctx": "request-ctx-xyz"})

    def get(self, path, **params):
        return self.client.get(f"/api/v1/{path}/", params)


class WiringTests(TestCase):
    def test_each_register_answers_to_its_web_tab(self):
        for path, (label, tab) in PATHS.items():
            self.assertEqual(MODEL_TABS[label], tab, path)

    def test_they_are_phone_screens_not_browser_pages(self):
        for _path, (_label, tab) in PATHS.items():
            self.assertIn(tab, mobile_access.SCREEN_TABS, tab)
            self.assertNotIn(tab, mobile_access.WEB_SCREEN_TABS, tab)

    def test_the_settings_and_conversations_pages_stay_in_the_browser(self):
        # The settings page holds the gateway key; it is not built natively.
        for tab in ("whatsapp_settings", "whatsapp_conversations"):
            self.assertIn(tab, mobile_access.WEB_SCREEN_TABS, tab)


class ListTests(Base):
    def test_template_and_message_are_listed(self):
        templates = rows(self.get("whatsapp/templates"))
        messages = rows(self.get("whatsapp/messages"))
        self.assertEqual([t["key"] for t in templates], ["sales.payment_receipt"])
        self.assertEqual(messages[0]["party_name"], "Ravi Traders")
        self.assertEqual(messages[0]["status"], "delivered")

    def test_the_gateway_reply_and_request_never_leave_the_server(self):
        listed = self.get("whatsapp/messages")
        self.assertEqual(listed.status_code, 200)
        detail = self.client.get(f"/api/v1/whatsapp/messages/{self.message.pk}/")
        self.assertEqual(detail.status_code, 200)
        for resp in (listed, detail):
            text = resp.content.decode()
            self.assertNotIn("gateway-reply-xyz", text)
            self.assertNotIn("request-ctx-xyz", text)
            self.assertNotIn("gateway_response", text)
            self.assertNotIn("api_request", text)

    def test_search_finds_a_message_by_document_number(self):
        self.assertEqual(len(rows(self.get("whatsapp/messages", search="RCT-1"))), 1)
        self.assertEqual(len(rows(self.get("whatsapp/messages", search="nothing-like-this"))), 0)


class ReadOnlyTests(Base):
    def test_nothing_can_be_written_through_the_phone(self):
        for path in PATHS:
            create = self.client.post(f"/api/v1/{path}/", {}, content_type="application/json")
            self.assertEqual(create.status_code, 405, (path, create.content))
            delete = self.client.delete(f"/api/v1/{path}/1/")
            self.assertIn(delete.status_code, (404, 405), path)
        self.assertTrue(WhatsappMessage.objects.filter(pk=self.message.pk).exists())
        self.assertTrue(WhatsappTemplate.objects.filter(pk=self.template.pk).exists())


class AccessTests(Base):
    def test_someone_without_the_tab_is_refused(self):
        from django.contrib.auth.models import Group
        from django.core.cache import cache

        from user.models import GroupTabPermission

        cache.clear()
        plain = get_user_model().objects.create_user("nobody", "n@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Items Only")
        plain.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="items", can_view=True)
        self.client.force_login(plain)
        for path in PATHS:
            self.assertEqual(self.get(path).status_code, 403, path)
