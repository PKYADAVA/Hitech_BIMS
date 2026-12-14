"""The phone's WhatsApp screens hold to the website's rights, checks and records."""
import dataclasses
from unittest import mock

from api.test_document_permissions import PhoneTestCase
from notification.conf import load_whatsapp_config
from notification.models import WhatsappMessage, WhatsappSettings, WhatsappTemplate
from notification.providers.whatsapp_mock import MockWhatsappProvider
from notification.services.whatsapp_service import WhatsappService

BASE = "/api/v1/whatsapp/"


class PhoneWhatsappTestCase(PhoneTestCase):
    def setUp(self):
        super().setUp()
        # A developer's .env may name a real gateway: every send here goes to a
        # mock sender of this test's own.
        sender = self.sender = WhatsappService(
            config=dataclasses.replace(load_whatsapp_config(), enabled=True, mock=True),
            provider=MockWhatsappProvider())
        patcher = mock.patch("notification.services.whatsapp_service.get_whatsapp_service",
                             return_value=sender)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.template = WhatsappTemplate.objects.create(
            key="sales.receipt", module="sales", name="Receipt", template_name="receipt",
            parameter_map=["PartyName"])

    def data(self, response):
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]

    def post(self, path, body=None):
        return self.phone.post(BASE + path, body or {}, format="json")


class RightsTests(PhoneWhatsappTestCase):
    def test_nothing_is_read_without_the_screens_view_right(self):
        for path in ("transaction/options", "transaction/documents", "contact-check?phone=9999999999",
                     "history", "template-options", "settings-page", "conversations/contacts",
                     "conversations/thread?phone=9999999999", "conversations/media?media_id=1"):
            self.assertEqual(self.phone.get(BASE + path).status_code, 403, path)


class SettingsTests(PhoneWhatsappTestCase):
    def test_view_reads_without_the_key_and_cannot_save_or_test(self):
        WhatsappSettings.objects.update_or_create(
            pk=1, defaults={"enabled": True, "mock": True, "api_key": "never-to-the-phone"})
        self.grant("whatsapp_settings", "view")
        response = self.phone.get(BASE + "settings-page")
        state = self.data(response)
        self.assertNotIn("never-to-the-phone", response.content.decode())
        self.assertTrue(state["api_key_in_db"])
        self.assertFalse(state["can_edit"])
        self.assertEqual([t["name"] for t in state["templates"]], ["Receipt"])
        self.assertEqual(self.post("settings-page", {"enabled": False}).status_code, 403)
        self.assertEqual(self.post("settings-page/test", {}).status_code, 403)
        self.assertTrue(WhatsappSettings.get_solo().enabled)

    def test_edit_saves_and_a_blank_key_keeps_the_saved_one(self):
        WhatsappSettings.objects.update_or_create(pk=1, defaults={"api_key": "kept"})
        self.grant("whatsapp_settings", "view", "edit")
        self.data(self.post("settings-page", {"enabled": True, "mock": True, "api_key": ""}))
        row = WhatsappSettings.get_solo()
        self.assertEqual((row.enabled, row.mock, row.api_key), (True, True, "kept"))
        self.data(self.post("settings-page", {"enabled": True, "mock": True, "clear_api_key": True}))
        self.assertEqual(WhatsappSettings.get_solo().api_key, "")

    def test_a_test_message_is_sent_and_logged(self):
        self.grant("whatsapp_settings", "view", "edit")
        result = self.data(self.post("settings-page/test", {
            "mobile": "9999999999", "template_id": self.template.pk,
            "parameters": {"PartyName": "Ram"}}))
        self.assertTrue(result["success"], result)
        self.assertEqual(WhatsappMessage.objects.get().module, "test")
        bad = self.post("settings-page/test", {"mobile": "12", "template_id": self.template.pk})
        self.assertEqual(bad.status_code, 400)


class ConversationTests(PhoneWhatsappTestCase):
    def test_reading_needs_history_and_replying_needs_the_sending_right(self):
        self.grant("whatsapp_conversations", "view")
        self.assertEqual(self.phone.get(BASE + "conversations/contacts").status_code, 403)
        self.grant("whatsapp_history", "view")
        self.data(self.phone.get(BASE + "conversations/contacts"))
        thread = self.data(self.phone.get(BASE + "conversations/thread?phone=9999999999"))
        self.assertIn("messages", thread)
        body = {"phone": "9999999999", "body": "Hello"}
        self.assertEqual(self.post("conversations/reply", body).status_code, 403)
        contact = {"name": "Ram", "phone": "9999999999", "party_type": "customer"}
        self.assertEqual(self.post("conversations/sync-contact", contact).status_code, 403)
        self.assertEqual(WhatsappMessage.objects.count(), 0)

        self.grant("whatsapp_transaction", "add")
        # Free text outside the 24-hour window is refused, and says why.
        outside = self.data(self.post("conversations/reply", body))
        self.assertFalse(outside["sent"])
        self.assertIn("24-hour", outside["error"])
        self.sender.send_template(self.template.key, "9999999999", {"PartyName": "Ram"})
        self.assertTrue(self.data(self.post("conversations/reply", body))["sent"])
        self.assertEqual(WhatsappMessage.objects.filter(message="Hello").count(), 2)
        self.data(self.post("conversations/sync-contact", contact))
        listed = self.data(self.phone.get(BASE + "conversations/contacts"))["contacts"]
        self.assertEqual([c["mobile"] for c in listed], ["9999999999"])


class HistoryTests(PhoneWhatsappTestCase):
    def setUp(self):
        super().setUp()
        self.failed = WhatsappMessage.objects.create(
            party_name="Ram", mobile="9999999999", module="sales", template=self.template,
            template_name="receipt", status="failed",
            api_request={"context": {"PartyName": "Ram"}})

    def test_rows_and_filters(self):
        self.grant("whatsapp_history", "view")
        page = self.data(self.phone.get(BASE + "history"))
        self.assertEqual(len(page["rows"]), 1)
        self.assertFalse(page["may_retry"])
        self.assertTrue(page["filters"]["statuses"])
        self.data(self.post("history/refresh-status"))
        self.assertEqual(self.post(f"history/{self.failed.pk}/retry").status_code, 403)
        self.assertEqual(WhatsappMessage.objects.count(), 1)

    def test_retry_with_the_right_to_edit(self):
        self.grant("whatsapp_history", "view", "edit")
        self.assertTrue(self.data(self.post(f"history/{self.failed.pk}/retry"))["sent"])
        self.assertEqual(WhatsappMessage.objects.filter(retry_of=self.failed).count(), 1)


class TemplateTests(PhoneWhatsappTestCase):
    def test_saved_with_the_web_forms_checks(self):
        self.grant("whatsapp_templates", "view", "add", "edit")
        refused = self.phone.post(BASE + "templates/", {
            "key": "x", "module": "sales", "name": "X", "template_name": ""}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        saved = self.phone.post(BASE + "templates/", {
            "key": "sales.new", "module": "sales", "name": "New", "template_name": "new",
            "parameter_map": ["PartyName"]}, format="json")
        self.assertEqual(saved.status_code, 201, saved.content)
        url = BASE + f"templates/{self.template.pk}/"
        changed = self.phone.patch(url, {"key": "other"}, format="json")
        self.assertEqual(changed.status_code, 400, changed.content)
        paused = self.phone.patch(url, {"is_active": False}, format="json")
        self.assertEqual(paused.status_code, 200, paused.content)

    def test_the_list_send_needs_the_sending_right(self):
        self.grant("whatsapp_templates", "view")
        url = f"templates/{self.template.pk}/send"
        body = {"phone": "9999999999", "values": {"PartyName": "Ram"}}
        self.assertEqual(self.post(url, body).status_code, 403)
        self.grant("whatsapp_transaction", "add")
        result = self.data(self.post(url, body))
        self.assertTrue(result["sent"])
        self.assertTrue(result["message_id"])  # the web's message names it
        self.assertEqual(WhatsappMessage.objects.get().module, "sales")


class TransactionTests(PhoneWhatsappTestCase):
    def test_a_document_outside_the_users_limits_cannot_be_sent(self):
        self.grant("whatsapp_transaction", "view", "add")
        row = {"doc_id": 5, "party_name": "Ram", "party_type": "customer", "party_id": 1,
               "doc_no": "INV-5", "mobile": "9999999999", "context": {}, "date": "2026-01-01"}
        body = {"module": "sales", "doc_id": 5, "template_id": self.template.pk}
        with mock.patch("notification.api_phone_whatsapp.may_send_document", return_value=True), \
                mock.patch("notification.api_phone_whatsapp.document_row", return_value=row), \
                mock.patch("notification.api_phone_whatsapp.rows_in_reach", return_value=[]):
            self.assertEqual(self.post("transaction/send", body).status_code, 404)
        self.assertEqual(WhatsappMessage.objects.count(), 0)

    def test_options_carry_the_active_templates(self):
        self.grant("whatsapp_transaction", "view")
        WhatsappTemplate.objects.create(key="off", module="sales", name="Off",
                                        template_name="off", is_active=False)
        options = self.data(self.phone.get(BASE + "transaction/options"))
        self.assertEqual([t["name"] for t in options["templates"]], ["Receipt"])
        documents = self.data(self.phone.get(
            BASE + "transaction/documents?from_date=2026-01-01&to_date=2026-01-31"))
        self.assertEqual(documents["rows"], [])
