"""Who the Send WhatsApp window opens for.

The window asks two addresses what to show.  Both used to need View on the
Messaging "WhatsApp Transaction" screen as well as the register's own WhatsApp
tick, so a role with only the tick was sent to the home page, the window read
that page as an empty answer and stopped with "Cannot read properties of
undefined (reading 'party_name')".  They now answer to the send right alone, and
refuse in JSON.
"""
from django.contrib.auth.models import Group
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from notification.tests import test_doc_sources as _sources
from user.models import GroupAccessProfile, GroupTabPermission


class DocumentButtonRightsTests(TestCase):
    def setUp(self):
        _sources.SourceRowTests.setUp(self)
        self.role = Group.objects.create(name="Bird sale desk")
        GroupAccessProfile.objects.create(group=self.role)       # set up, nothing ticked
        self.person = get_user_model().objects.create_user("desk", password="pw12345!")
        self.person.groups.add(self.role)
        self.client.force_login(self.person)

    _till = _sources.SourceRowTests._till

    def grant(self, tab, **rights):
        GroupTabPermission.objects.filter(group=self.role, tab_code=tab).delete()
        GroupTabPermission.objects.create(group=self.role, tab_code=tab, can_view=True, **rights)

    def one(self):
        return self.client.get(reverse("whatsapp_transaction_document"),
                               {"module": "bird_sale", "doc_id": self.sale.id})

    def several(self):
        return self.client.get(reverse("whatsapp_transaction_documents"),
                               {"module": "bird_sale", "doc_ids": str(self.sale.id)})

    def test_the_registers_own_tick_is_enough_to_open_the_window(self):
        self.grant("bird_sale_list", can_whatsapp=True)
        for call in (self.one, self.several):
            with self.subTest(call=call.__name__):
                response = call()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response["Content-Type"], "application/json")

    def test_without_it_the_answer_is_a_json_refusal_not_the_home_page(self):
        self.grant("bird_sale_list")                              # view only, no WhatsApp tick
        for call in (self.one, self.several):
            with self.subTest(call=call.__name__):
                response = call()
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response["Content-Type"], "application/json")
                self.assertIn("permission", response.json()["error"])

    def test_another_registers_tick_does_not_help(self):
        self.grant("chick_sale_list", can_whatsapp=True)
        self.assertEqual(self.one().status_code, 403)

    def test_add_on_the_sender_screen_still_sends_any_register(self):
        self.grant("whatsapp_transaction", can_add=True)
        self.assertEqual(self.one().status_code, 200)

    def test_the_messaging_screen_itself_is_still_held_to_its_view(self):
        response = self.client.get(reverse("whatsapp_transaction_source"), {"module": "bird_sale"})
        self.assertEqual(response.status_code, 302)               # to the home page, as before
