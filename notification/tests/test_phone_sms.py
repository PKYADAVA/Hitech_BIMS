"""The phone's SMS screens hold to the website's rights, checks and figures."""
import dataclasses
from unittest import mock

from api.test_document_permissions import PhoneTestCase
from notification.conf import load_config
from notification.models import SmsMessage, SmsSettings, SmsTemplate
from notification.services.sms_service import SmsService


class PhoneSmsTestCase(PhoneTestCase):
    def setUp(self):
        super().setUp()
        # A developer's .env may name a real gateway, so both places that send are
        # handed a mock sender of this test's own.
        sender = SmsService(config=dataclasses.replace(load_config(), enabled=True, mock=True))
        for target in ("notification.api.get_sms_service", "notification.views.get_sms_service"):
            patcher = mock.patch(target, return_value=sender)
            patcher.start()
            self.addCleanup(patcher.stop)

    def data(self, response):
        return response.json()["data"]


class RightsTests(PhoneSmsTestCase):
    def test_nothing_is_read_without_the_screens_view_right(self):
        for url in ("/api/v1/sms/transaction/options", "/api/v1/sms/transaction/documents",
                    "/api/v1/sms/parties", "/api/v1/sms/doc-sources", "/api/v1/sms/history",
                    "/api/v1/sms/settings-page", "/api/v1/sms/template-options"):
            self.assertEqual(self.phone.get(url).status_code, 403, url)
        preview = self.phone.post("/api/v1/sms/transaction/preview", {}, format="json")
        self.assertEqual(preview.status_code, 403)

    def test_transaction_view_opens_its_own_reads_but_no_sending(self):
        self.grant("sms_transaction", "view")
        SmsTemplate.objects.create(key="a", module="sales", name="Active", body="Hi")
        SmsTemplate.objects.create(key="b", module="sales", name="Off", body="Hi", is_active=False)

        options = self.data(self.phone.get("/api/v1/sms/transaction/options"))
        self.assertEqual([t["name"] for t in options["templates"]], ["Active"])
        self.assertFalse(options["may_send"])
        self.assertIn("CompanyName", options["generics"])
        self.assertTrue(any(s["has_location"] for s in options["sources"]))

        documents = self.data(self.phone.get(
            "/api/v1/sms/transaction/documents?from_date=2026-01-01&to_date=2026-01-31"))
        self.assertEqual(documents["rows"], [])
        self.assertEqual(self.phone.get("/api/v1/sms/history").status_code, 403)


class ReachTests(PhoneSmsTestCase):
    """A document the list would not show cannot be previewed or sent by its number."""

    def setUp(self):
        super().setUp()
        self.grant("sms_transaction", "view", "add")
        self.template = SmsTemplate.objects.create(key="t", module="sales", name="T", body="Hi")
        row = {"doc_id": 5, "party_name": "Ram", "party_type": "customer", "party_id": 1,
               "doc_no": "INV-5", "mobile": "9999999999", "context": {}, "date": "2026-01-01"}
        patcher = mock.patch.dict("notification.api.DOC_SOURCES",
                                  {"sales": {"rows": lambda *a, **k: [dict(row)],
                                             "label": "Sales", "party_type": "customer"}})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.body = {"module": "sales", "doc_id": 5, "template_id": self.template.pk}

    def test_outside_the_users_limits(self):
        with mock.patch("notification.api.rows_in_reach", return_value=[]):
            for action in ("preview", "send"):
                response = self.phone.post(f"/api/v1/sms/transaction/{action}", self.body, format="json")
                self.assertEqual(response.status_code, 404, action)
        self.assertEqual(SmsMessage.objects.count(), 0)

    def test_inside_them(self):
        with mock.patch("notification.api.rows_in_reach", side_effect=lambda user, module, rows: rows):
            response = self.phone.post("/api/v1/sms/transaction/send", self.body, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SmsMessage.objects.get().document_no, "INV-5")


class HistoryTests(PhoneSmsTestCase):
    def setUp(self):
        super().setUp()
        for status, name in (("sent", "Ram"), ("failed", "Shyam")):
            SmsMessage.objects.create(party_name=name, mobile="9999999999", module="manual",
                                      message="Hi", status=status)

    def test_rows_figures_and_filters(self):
        self.grant("sms_history", "view")
        history = self.data(self.phone.get("/api/v1/sms/history?status=failed"))
        self.assertEqual([r["party_name"] for r in history["rows"]], ["Shyam"])
        self.assertTrue(history["rows"][0]["can_retry"])
        self.assertEqual((history["stats"]["today"], history["stats"]["failed"]), (2, 1))
        self.assertIn({"id": "failed", "name": "Failed"}, history["filters"]["statuses"])
        self.assertFalse(history["may_retry"])


class SettingsTests(PhoneSmsTestCase):
    URL = "/api/v1/sms/settings-page"

    def form(self, **changes):
        return {"enabled": True, "mock": True, "sender_id": "htfarm", "entity_id": "1",
                "default_country_code": "91", "api_key": "secret", "clear_api_key": False, **changes}

    def test_view_reads_and_cannot_change(self):
        self.grant("sms_settings", "view")
        self.assertFalse(self.data(self.phone.get(self.URL))["can_edit"])
        self.assertEqual(self.phone.post(self.URL, self.form(), format="json").status_code, 403)
        test = self.phone.post(self.URL + "/test", {"mobile": "9999999999"}, format="json")
        self.assertEqual(test.status_code, 403)
        self.assertEqual(SmsMessage.objects.count(), 0)

    def test_saving_runs_the_web_pages_checks_and_hides_the_key(self):
        self.grant("sms_settings", "view", "edit")
        bad = self.phone.post(self.URL, self.form(sender_id="no spaces"), format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("Sender ID", bad.content.decode())

        self.assertEqual(self.phone.post(self.URL, self.form(), format="json").status_code, 200)
        self.assertEqual(SmsSettings.get_solo().sender_id, "HTFARM")
        shown = self.phone.get(self.URL)
        self.assertTrue(self.data(shown)["api_key_in_db"])
        self.assertNotIn("secret", shown.content.decode())

    def test_send_test_is_logged(self):
        self.grant("sms_settings", "view", "edit")
        response = self.phone.post(self.URL + "/test", {"mobile": "9999999999"}, format="json")
        self.assertTrue(self.data(response)["success"])
        self.assertEqual(SmsMessage.objects.get().module, "test")


class TemplateTests(PhoneSmsTestCase):
    URL = "/api/v1/sms/templates/"

    def setUp(self):
        super().setUp()
        self.grant("sms_templates", "view", "add", "edit")

    def form(self, **changes):
        return {"key": "sales.thanks", "module": "sales", "transaction": "", "name": "Thanks",
                "body": "Hi {CustomerName}", **changes}

    def test_the_web_forms_checks(self):
        for changes, words in (({"body": "Hi {CustomerName"}, "without its pair"),
                               ({"transaction": "bird_receipt"}, "valid transaction")):
            response = self.phone.post(self.URL, self.form(**changes), format="json")
            self.assertEqual(response.status_code, 400, changes)
            self.assertIn(words, response.content.decode())
        self.assertEqual(SmsTemplate.objects.count(), 0)

    def test_saved_with_its_author_and_a_key_that_stays(self):
        response = self.phone.post(self.URL, self.form(), format="json")
        self.assertEqual(response.status_code, 201, response.content)
        template = SmsTemplate.objects.get()
        self.assertEqual(template.created_by, self.user)
        self.assertEqual(self.data(response)["module_label"], "Sales")

        url = f"{self.URL}{template.pk}/"
        self.assertEqual(self.phone.patch(url, {"key": "other"}, format="json").status_code, 400)
        self.assertEqual(self.phone.patch(url, {"name": "Thank you"}, format="json").status_code, 200)

    def test_switching_off_an_old_template_is_not_re_checked(self):
        template = SmsTemplate.objects.create(key="old", module="gone", name="Old", body="Hi {")
        response = self.phone.patch(f"{self.URL}{template.pk}/", {"is_active": False}, format="json")
        self.assertEqual(response.status_code, 200, response.content)

    def test_options_and_the_module_filter(self):
        SmsTemplate.objects.create(key="a", module="sales", name="A", body="Hi")
        SmsTemplate.objects.create(key="b", module="hr", name="B", body="Hi")
        options = self.data(self.phone.get("/api/v1/sms/template-options"))
        self.assertIn({"id": "sales", "name": "Sales"}, options["places"]["module"])
        self.assertIn("broiler", options["transactions"])
        listed = self.data(self.phone.get(self.URL + "?module=hr"))
        rows = listed["results"] if isinstance(listed, dict) else listed
        self.assertEqual([r["key"] for r in rows], ["b"])
