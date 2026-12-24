"""The requester's note reaches the feed requirement ledger.

A user without the edit right raises a change request with a note; when a
reviewer approves it the Daily Entry changes, the ledger reverses the old
adjustment and writes the new one, and both rows should say why — in the
requester's own words, not "Daily Entry edited". Direct edits keep the
automatic reason.
"""
import json
from decimal import Decimal as D

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from broiler.models import DailyEntry, FeedRequirementLedger as L
from broiler.test_feed_ledger_hardening import Hard
from hatchery.models import ChangeRequest


class ChangeRequestReasonTests(Hard, TestCase):
    def setUp(self):
        self.build()
        U = get_user_model()
        self.requester = U.objects.create_user("clerk", password="x")
        self.reviewer = U.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(self.reviewer)
        with self.commit():
            self.e = self.entry(2, mortality=3)        # written directly, before the request

    def request(self, note, action="edit", mortality=8):
        payload = ({"farm": self.farm.id, "batch": self.batch.id, "mortality": mortality,
                    "culls": 0, "date": self.e.date.isoformat()}
                   if action == "edit" else None)
        return ChangeRequest.objects.create(
            module="daily_entry", object_id=self.e.id, action=action, payload=payload,
            note=note, requested_by=self.requester)

    def approve(self, cr):
        with self.commit():
            r = self.client.post(reverse("change_request_api_review", args=[cr.id, "approve"]),
                                 data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        cr.refresh_from_db()
        self.assertEqual(cr.status, "approved")

    def rows_after(self, last_id):
        return list(L.objects.filter(id__gt=last_id).order_by("id"))

    def last_id(self):
        return L.objects.order_by("-id").values_list("id", flat=True).first() or 0

    def test_the_requesters_note_is_on_the_reversal_and_the_new_row(self):
        before = self.last_id()
        cr = self.request("Farmer's count rechecked on Sunday: 8 birds, not 3")
        self.approve(cr)
        self.assertEqual(DailyEntry.objects.get(pk=self.e.pk).mortality, 8)
        rows = self.rows_after(before)
        self.assertEqual(len(rows), 2)                      # one reversal, one replacement
        reversal = [r for r in rows if r.reverses_id][0]
        new = [r for r in rows if not r.reverses_id][0]
        want = f"Change request #{cr.id}: Farmer's count rechecked on Sunday: 8 birds, not 3"
        self.assertEqual((reversal.reason, new.reason), (want, want))
        self.assertLess(reversal.adjustment_kg, 0)
        self.assertEqual(new.birds, 8)
        # attributed to the person who applied it
        self.assertEqual({r.created_by_id for r in rows}, {self.reviewer.id})

    def test_the_old_row_keeps_its_own_reason(self):
        original = L.objects.get(reverses__isnull=True)
        self.assertEqual(original.reason, "Daily Entry created")
        self.approve(self.request("Typo"))
        original.refresh_from_db()
        self.assertEqual(original.reason, "Daily Entry created")

    def test_a_request_without_a_note_is_still_traceable(self):
        before = self.last_id()
        cr = self.request("   ")
        self.approve(cr)
        self.assertEqual({r.reason for r in self.rows_after(before)},
                         {f"Change request #{cr.id} approved"})

    def test_a_long_note_is_cut_to_what_the_ledger_stores(self):
        before = self.last_id()
        self.approve(self.request("x " * 300))
        for r in self.rows_after(before):
            self.assertLessEqual(len(r.reason), 255)
            self.assertTrue(r.reason.startswith("Change request #"))

    def test_an_approved_deletion_carries_the_note_on_its_reversal(self):
        before = self.last_id()
        cr = self.request("Entered against the wrong farm", action="delete")
        self.approve(cr)
        self.assertFalse(DailyEntry.objects.filter(pk=self.e.pk).exists())
        (reversal,) = self.rows_after(before)
        self.assertEqual(reversal.reason, f"Change request #{cr.id}: Entered against the wrong farm")
        self.assertEqual(self.net(), D(0))

    def test_a_direct_edit_afterwards_falls_back_to_the_automatic_reason(self):
        self.approve(self.request("Recount"))
        before = self.last_id()
        with self.commit():
            e = DailyEntry.objects.get(pk=self.e.pk)
            e.mortality = 5
            e.save()
        rows = self.rows_after(before)
        self.assertTrue(rows)
        self.assertEqual({r.reason for r in rows}, {"Daily Entry edited"})

    def test_a_rejected_request_changes_nothing(self):
        before = self.last_id()
        cr = self.request("No thanks")
        r = self.client.post(reverse("change_request_api_review", args=[cr.id, "reject"]),
                             data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.rows_after(before), [])
        self.assertEqual(DailyEntry.objects.get(pk=self.e.pk).mortality, 3)
