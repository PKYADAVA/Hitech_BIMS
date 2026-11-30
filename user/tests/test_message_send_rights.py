"""SMS and WhatsApp: who may send, and who may change the templates.

Sending asks for Add on the Transaction Send screen of that channel, from every
screen with a Send button. Templates follow the matrix like any other master.
The sender is faked here: nothing leaves the machine.
"""
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from notification.models import SmsTemplate, WhatsappTemplate
from user.models import GroupTabPermission

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
CHANNELS = (
    ("sms", SmsTemplate, "notification.views.get_sms_service"),
    ("whatsapp", WhatsappTemplate,
     "notification.services.whatsapp_service.get_whatsapp_service"),
)


class MessageRightsTestCase(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name="Role under test")
        user = User.objects.create_user("worker", password="pw")
        user.groups.add(self.group)
        # A role that has been set up, with nothing to do with messaging.
        self.grant("region", view=True)
        self.client.force_login(user)
        self.templates = {
            "sms": SmsTemplate.objects.create(key="probe", name="Probe", body="Hello"),
            "whatsapp": WhatsappTemplate.objects.create(key="probe", name="Probe"),
        }

    def grant(self, tab, **ticks):
        GroupTabPermission.objects.filter(group=self.group, tab_code=tab).delete()
        GroupTabPermission.objects.create(
            group=self.group, tab_code=tab,
            **{"can_%s" % action: on for action, on in ticks.items()})

    def post(self, name, pk, data=None):
        return self.client.post(reverse(name, args=[pk]), data or {}, **AJAX)

    def delete(self, name, pk):
        return self.client.delete(reverse(name, args=[pk]), **AJAX)

    def send(self, channel, service_path):
        sent = mock.MagicMock()
        result = mock.MagicMock(success=True, status="sent", message_id="1",
                                provider_message_id="probe-1", provider_response="",
                                error="")
        sent.return_value.send_template.return_value = result
        with mock.patch(service_path, sent):
            response = self.post("%s_template_send" % channel, self.templates[channel].id,
                                 {"phone": "9000000000"})
        return response, sent.return_value.method_calls


class NoMessagingRightsTests(MessageRightsTestCase):
    def test_cannot_send_a_template(self):
        for channel, _model, service in CHANNELS:
            with self.subTest(channel=channel):
                response, calls = self.send(channel, service)
                self.assertEqual(response.status_code, 403)
                self.assertEqual(calls, [])

    def test_seeing_the_templates_screen_is_not_enough_to_send(self):
        for channel, _model, service in CHANNELS:
            with self.subTest(channel=channel):
                self.grant("%s_templates" % channel, view=True)
                response, calls = self.send(channel, service)
                self.assertEqual((response.status_code, calls), (403, []))

    def test_cannot_create_delete_or_switch_off_a_template(self):
        for channel, model, _service in CHANNELS:
            with self.subTest(channel=channel):
                self.grant("%s_templates" % channel, view=True)
                pk = self.templates[channel].id
                made = self.client.post(
                    reverse("%s_template_create" % channel),
                    {"key": "sneaky", "name": "Sneaky", "body": "x"}, **AJAX)
                off = self.post("%s_template_toggle_active" % channel, pk)
                gone = self.delete("%s_template_delete" % channel, pk)
                self.assertEqual(
                    [made.status_code, off.status_code, gone.status_code], [403] * 3)
                self.assertTrue(model.objects.get(id=pk).is_active)
                self.assertEqual(model.objects.filter(key="sneaky").count(), 0)


class ListAddressTests(MessageRightsTestCase):
    def test_posting_to_the_list_address_cannot_create_a_template(self):
        for channel, model, _service in CHANNELS:
            with self.subTest(channel=channel):
                self.grant("%s_templates" % channel, view=True)
                url = reverse("%s_template_list" % channel)
                made = self.client.post(url, {"key": "sneaky", "name": "Sneaky",
                                              "body": "x"}, **AJAX)
                self.assertEqual(made.status_code, 403)
                self.assertEqual(model.objects.filter(key="sneaky").count(), 0)
                self.assertEqual(self.client.get(url, **AJAX).status_code, 200)


class WithRightsTests(MessageRightsTestCase):
    def test_add_on_transaction_send_lets_a_template_be_sent(self):
        for channel, _model, service in CHANNELS:
            with self.subTest(channel=channel):
                self.grant("%s_transaction" % channel, view=True, add=True)
                response, calls = self.send(channel, service)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(len(calls), 1)

    def test_template_rights_still_manage_templates(self):
        for channel, model, _service in CHANNELS:
            with self.subTest(channel=channel):
                self.grant("%s_templates" % channel, view=True, edit=True, delete=True)
                pk = self.templates[channel].id
                self.assertEqual(
                    self.post("%s_template_toggle_active" % channel, pk).status_code, 200)
                self.assertEqual(
                    self.delete("%s_template_delete" % channel, pk).status_code, 200)
                self.assertFalse(model.objects.filter(id=pk).exists())

    def test_the_templates_screen_says_whether_send_may_be_offered(self):
        for channel, _model, _service in CHANNELS:
            with self.subTest(channel=channel):
                self.grant("%s_templates" % channel, view=True)
                url = reverse("%s_templates" % channel)
                self.assertFalse(self.client.get(url).context["can_send"])
                self.grant("%s_transaction" % channel, view=True, add=True)
                self.assertTrue(self.client.get(url).context["can_send"])
