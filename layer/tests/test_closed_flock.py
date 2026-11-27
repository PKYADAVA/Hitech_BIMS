"""A closed flock: its bird counts stay as they are until the closure is cancelled, the closure itself can be
corrected, and old entries say why they cannot change.

6,000 birds were placed on 2 March. 100 were sold on the 11th, the other 5,900 culled on the 12th, and the flock
closed on the 13th."""
from datetime import date

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from layer import forms, workflow
from layer.models import (LayerBirdLedger, LayerBirdSale, LayerChickReceipt, LayerDailyRecord, LayerFlock,
                          LayerFlockClosure, LayerPlacement)
from layer.tests.factories import make_receipt, post, sales_world


class ClosedFlockBase(TestCase):
    def setUp(self):
        w = self.w = sales_world()
        self.admin, self.flock, self.shed = w["admin"], w["flock"], w["shed_a"]
        self.client.force_login(self.admin)
        self.sale = post(LayerBirdSale.objects.create(date=date(2026, 3, 11), flock=self.flock, shed=self.shed,
                                                      customer=w["customer"], birds=100, rate_basis="bird",
                                                      rate=90), self.admin)
        self.record = post(LayerDailyRecord.objects.create(date=date(2026, 3, 12), flock=self.flock, shed=self.shed,
                                                           mortality=0, culls=5900), self.admin)
        self.closure = post(LayerFlockClosure.objects.create(date=date(2026, 3, 13), flock=self.flock), self.admin)

    def fresh(self, doc):
        return type(doc).objects.get(pk=doc.pk)

    def state(self):
        return LayerFlock.objects.get(pk=self.flock.pk).status, self.flock.live_birds()


class BirdCountsStayTests(ClosedFlockBase):
    def test_deleting_an_entry_that_would_bring_birds_back_is_refused_and_changes_nothing(self):
        rows = LayerBirdLedger.objects.count()
        for doc in (self.record, self.sale):
            with self.subTest(doc=type(doc).__name__):
                with self.assertRaisesMessage(ValidationError, "Cancel its flock closure first"):
                    workflow.remove(self.fresh(doc), self.admin, "Entered twice")
                self.assertEqual(self.fresh(doc).status, "posted")
        self.assertEqual((self.state(), LayerBirdLedger.objects.count()), (("closed", 0), rows))

    def test_cancelling_one_is_refused_too(self):
        for doc in (self.record, self.sale):
            with self.subTest(doc=type(doc).__name__):
                with self.assertRaisesMessage(ValidationError, "Cancel its flock closure first"):
                    workflow.transition(self.fresh(doc), "cancel", self.admin, reason="Wrong")
                self.assertEqual(self.fresh(doc).status, "posted")
        self.assertEqual(self.state(), ("closed", 0))

    def test_correcting_one_is_refused_and_says_what_to_do(self):
        row = self.fresh(self.record)
        row.culls, row.mortality = 5899, 1
        with self.assertRaisesMessage(ValidationError, "Cancel its flock closure first"):
            workflow.amend(row, self.admin, "Counted again", row.save)
        self.assertEqual((self.fresh(self.record).culls, self.state()), (5900, ("closed", 0)))

    def test_the_placement_cannot_be_undone_either(self):
        placement = LayerPlacement.objects.get(flock=self.flock, status="posted")
        with self.assertRaises(ValidationError):
            workflow.remove(placement, self.admin, "x")
        self.assertEqual(self.state(), ("closed", 0))

    def test_no_ledger_row_can_be_added_by_any_route(self):
        with self.assertRaisesMessage(ValidationError, "is closed"):
            LayerBirdLedger.objects.create(date=date(2026, 3, 12), flock=self.flock, shed=self.shed,
                                           movement_type="culling", quantity=1,
                                           source_content_type_id=1, source_object_id=1)

    def test_the_website_says_why_a_delete_was_refused(self):
        response = self.client.post(reverse("layer_daily_record_delete", args=[self.record.pk]),
                                    {"reason": "Entered twice"})
        self.assertIn("Cancel its flock closure first", " ".join(str(m) for m in get_messages(response.wsgi_request)))
        self.assertEqual(self.state(), ("closed", 0))

    def test_once_the_closure_is_cancelled_the_entry_can_be_corrected_and_the_flock_closed_again(self):
        workflow.transition(self.closure, "cancel", self.admin, reason="To correct the last day")
        row = self.fresh(self.record)
        row.culls, row.mortality = 5899, 1
        workflow.amend(row, self.admin, "Counted again", row.save)
        post(LayerFlockClosure.objects.create(date=date(2026, 3, 13), flock=self.flock), self.admin)
        self.assertEqual(self.state(), ("closed", 0))

    def test_deleting_the_closure_reopens_the_flock(self):
        workflow.remove(self.fresh(self.closure), self.admin, "Closed too soon")
        self.assertEqual(self.state()[0], "active")
        workflow.remove(self.fresh(self.record), self.admin, "Entered twice")
        self.assertEqual(self.state(), ("active", 5900))


class FormsOfSavedEntriesTests(ClosedFlockBase):
    def offers(self, form_class, instance=None):
        form = form_class(user=self.admin, **({"instance": instance} if instance else {}))
        return form.fields["flock"].queryset.filter(pk=self.flock.pk).exists()

    def test_saved_entries_keep_their_flock_and_new_ones_do_not_get_it(self):
        receipt = LayerChickReceipt.objects.filter(flock=self.flock).get()
        placement = LayerPlacement.objects.get(flock=self.flock)
        for form_class, doc in ((forms.LayerFlockClosureForm, self.closure), (forms.LayerDailyRecordForm, self.record),
                                (forms.LayerBirdSaleForm, self.sale), (forms.LayerPlacementForm, placement),
                                (forms.LayerChickReceiptForm, receipt)):
            with self.subTest(form=form_class.__name__):
                self.assertTrue(self.offers(form_class, doc))
                self.assertFalse(self.offers(form_class))
        self.assertFalse(self.offers(forms.LayerBirdTransferForm))
        self.assertTrue(self.offers(forms.LayerFlockExpenseForm))                # bills still arrive

    def test_the_closure_can_be_corrected_on_the_website(self):
        response = self.client.post(reverse("layer_flock_closure_edit", args=[self.closure.pk]), {
            "date": "2026-03-13", "flock": self.flock.pk, "reason": "other", "remarks": "",
            "amend_reason": "Wrong reason"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual((self.fresh(self.closure).reason, self.state()), ("other", ("closed", 0)))

    def test_an_old_entrys_web_form_says_the_flock_is_closed(self):
        response = self.client.post(reverse("layer_daily_record_edit", args=[self.record.pk]), {
            "date": "2026-03-12", "flock": self.flock.pk, "shed": self.shed.pk, "mortality": 1, "culls": 5899,
            "amend_reason": "Counted again"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This flock is closed. Cancel its flock closure first")
        self.assertNotContains(response, "Select a valid choice")

    def test_chicks_cannot_be_posted_for_a_closed_flock_but_an_old_receipt_can_still_be_checked(self):
        late = make_receipt(self.w, qty=100, free=0, dead=0, on=date(2026, 3, 14))
        with self.assertRaisesMessage(ValidationError, "no more chicks can be received"):
            workflow.transition(late, "submit", self.admin)
        LayerChickReceipt.objects.filter(flock=self.flock, status="posted").get().full_clean()
