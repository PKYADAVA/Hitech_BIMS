"""The pick-list answers the phone needs to enter a bound field the way the web does."""
from django.contrib.auth import get_user_model
from django.test import TestCase

from picklist.bindable_fields import BINDABLE_FIELDS
from picklist.models import FieldPicklistBinding, Picklist, PicklistValue

URL = "/api/v1/picklists/field-config"


class PicklistFieldConfigTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("pl_user", "p@x.com", "Str0ngPass!")

    def get(self):
        self.client.force_login(self.user)
        resp = self.client.get(URL)
        self.assertEqual(resp.status_code, 200, resp.content)
        body = resp.json()
        return body.get("data", body)

    def test_it_needs_a_signed_in_user(self):
        self.assertIn(self.client.get(URL).status_code, (401, 403))

    def test_every_bindable_field_is_answered(self):
        data = self.get()
        for entry in BINDABLE_FIELDS:
            path = f'{entry["app_label"]}.{entry["model_name"]}.{entry["field_name"]}'
            with self.subTest(path=path):
                self.assertIn(path, data)
                self.assertEqual(data[path]["mode"], "FREE_TEXT")  # nothing bound yet
                self.assertEqual(data[path]["options"], [])

    def test_a_bound_field_carries_the_admins_choices_in_order(self):
        pl = Picklist.objects.create(key="party-category", name="Party Category")
        PicklistValue.objects.create(picklist=pl, value="Retail", sort_order=2)
        PicklistValue.objects.create(picklist=pl, value="Wholesale", label="Wholesale Trade", sort_order=1)
        PicklistValue.objects.create(picklist=pl, value="Old", sort_order=3, is_active=False)
        FieldPicklistBinding.objects.create(
            app_label="sales", model_name="Customer", field_name="party_category",
            mode=FieldPicklistBinding.Mode.PICKLIST, picklist=pl, is_required=True)

        cfg = self.get()["sales.Customer.party_category"]
        self.assertEqual(cfg["mode"], "PICKLIST")
        self.assertTrue(cfg["required"])
        self.assertEqual(cfg["options"], [{"value": "Wholesale", "label": "Wholesale Trade"},
                                          {"value": "Retail", "label": "Retail"}])
