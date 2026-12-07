"""The duplicate-entry alert on the Layer Add pages.

What makes two Layer documents "the same" is pinned here, along with the two
things that are specific to this module: the answer is limited to what the
user may open, and a cancelled document is not "already recorded".
"""
from datetime import date

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from layer.duplicates import IDENTITY, NUMBERS, fields_for
from layer.models import LayerDailyRecord, LayerChickReceipt, WorkflowDocument
from layer.tests.factories import housed_world, make_receipt, plain_user
from user.models import GroupTabPermission

DAY = date(2026, 3, 10)


class LayerDuplicateTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])
        self.record = LayerDailyRecord.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], mortality=3, culls=1)

    def ask(self, key, client=None, **params):
        response = (client or self.client).get(reverse("layer_duplicate_check", args=[key]), params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["matches"]

    def daily(self, **over):
        p = dict(date=DAY.isoformat(), flock=self.w["flock"].id, shed=self.w["shed_a"].id)
        p.update(over)
        return p

    # -- the identity rule -----------------------------------------------------

    def test_the_same_day_flock_and_shed_is_flagged_and_links_to_it(self):
        matches = self.ask("daily_record", **self.daily())
        self.assertEqual([m["id"] for m in matches], [self.record.id])
        self.assertIn(self.record.record_no, matches[0]["text"])
        self.assertEqual(matches[0]["url"],
                         reverse("layer_daily_record_detail", args=[self.record.id]))

    def test_another_shed_or_day_is_not_the_same_record(self):
        self.assertEqual(self.ask("daily_record", **self.daily(shed=self.w["shed_b"].id)), [])
        self.assertEqual(self.ask("daily_record", **self.daily(date="2026-03-11")), [])

    def test_nothing_is_asked_until_every_identifying_field_is_filled(self):
        # With no shed chosen, every record of the flock that day would match.
        self.assertEqual(self.ask("daily_record", date=DAY.isoformat(),
                                  flock=self.w["flock"].id), [])

    def test_a_cancelled_document_is_not_already_recorded(self):
        LayerDailyRecord.objects.filter(pk=self.record.pk).update(
            status=WorkflowDocument.CANCELLED)
        self.assertEqual(self.ask("daily_record", **self.daily()), [])

    def test_the_record_being_edited_is_not_its_own_twin(self):
        self.assertEqual(self.ask("daily_record", **self.daily(), exclude=self.record.id), [])

    # -- typed numbers -----------------------------------------------------------

    def test_an_invoice_number_repeats_only_for_the_same_supplier(self):
        receipt = make_receipt(self.w, on=date(2026, 3, 5), invoice_no="INV-7")
        matches = self.ask("chick_receipt", supplier=self.w["supplier"].id, invoice_no="inv-7")
        self.assertEqual([m["id"] for m in matches], [receipt.id])
        self.assertTrue(matches[0]["number"])
        self.assertIn("Invoice No inv-7 is already used", matches[0]["text"])
        self.assertEqual(self.ask("chick_receipt", invoice_no="INV-7"), [])   # no supplier yet
        self.assertEqual(LayerChickReceipt.objects.filter(invoice_no="INV-7").count(), 1)

    # -- who may ask ---------------------------------------------------------------

    def test_someone_who_may_not_create_that_document_learns_nothing(self):
        group = Group.objects.create(name="Viewers")
        # A configured group that does not include Daily Record's add right.
        GroupTabPermission.objects.create(group=group, tab_code="layer_flock_list",
                                          can_view=True)
        user = plain_user("watcher", groups=[group])
        self.client.force_login(user)
        # Without the Layer Dashboard right the address itself is closed to them...
        response = self.client.get(reverse("layer_duplicate_check", args=["daily_record"]),
                                   self.daily())
        self.assertNotEqual(response.status_code, 200)
        # ...and with it, the check still refuses to speak about a document they cannot add.
        GroupTabPermission.objects.create(group=group, tab_code="layer_dashboard", can_view=True)
        self.assertEqual(self.ask("daily_record", **self.daily()), [])

    def test_signed_out_is_sent_to_log_in_and_an_unknown_key_is_404(self):
        self.assertEqual(self.client.get(reverse("layer_duplicate_check", args=["nope"])).status_code, 404)
        self.client.logout()
        response = self.client.get(reverse("layer_duplicate_check", args=["daily_record"]),
                                   self.daily())
        self.assertEqual(response.status_code, 302)

    # -- every document type ----------------------------------------------------------

    def test_every_type_answers_a_complete_and_an_empty_query(self):
        """A field name that does not exist on the model only fails when asked."""
        full = {}
        for key in IDENTITY:
            for name in fields_for(key):
                full[name] = "1"
        full.update(date=DAY.isoformat())
        for key in IDENTITY:
            self.ask(key, **{n: full[n] for n in fields_for(key)})
            self.ask(key)

    def test_every_add_page_carries_the_alert(self):
        missing = []
        for key in IDENTITY:
            try:
                url = reverse(f"layer_{key}_add")
            except Exception:
                continue
            response = self.client.get(url)
            if response.status_code != 200:
                missing.append(f"{key}: HTTP {response.status_code}")
            elif "DupAlert.watch" not in response.content.decode():
                missing.append(f"{key}: no alert")
        self.assertEqual(missing, [])

    def test_the_numbers_named_exist_on_the_models(self):
        from layer.views import DOCS
        for key, entries in NUMBERS.items():
            model = DOCS[key]["model"]
            for field, _label, scope in entries:
                for name in (field, *scope):
                    model._meta.get_field(name)

    def test_the_multi_row_sheets_carry_the_alert_too(self):
        from layer.registry import MULTI
        missing = []
        for key, spec in MULTI.items():
            if spec["kind"] != "doc" or key not in IDENTITY:
                continue
            response = self.client.get(reverse(f"layer_{key}_multi"))
            if response.status_code != 200 or "DupAlert.watch" not in response.content.decode():
                missing.append(f"{key}: HTTP {response.status_code}")
        self.assertEqual(missing, [])
