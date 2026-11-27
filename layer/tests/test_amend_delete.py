"""Editing and deleting entries after they are posted.

A correction reverses the stored entry (appending reversing ledger rows and stock
documents - nothing is rewritten) and posts the new figures, all in one
transaction, with a logged reason. These tests pin down that the ledgers stay
consistent, that a refused correction changes nothing, and that the rights are
checked.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from inventory.models import warehouse_item_stock
from layer.models import (DAILY_RECORD, EGG_GRADING, FEED_CONSUMPTION, LayerBirdLedger,
                          LayerChickReceipt, LayerDailyRecord, LayerDocumentLog, LayerEggCollection,
                          LayerEggGrading, LayerEggGradingLine, LayerFeedConsumption, LayerPlacement,
                          LayerStockLink, LayerWorkflowPermission, WorkflowDocument)
from layer import workflow
from layer.tests.factories import egg_world, housed_world, plain_user, post
from user.models import GroupTabPermission

D = date(2026, 3, 10)
RECORD = {"date": "2026-03-10", "mortality": 5, "culls": 2}


def stock(w, item=None, store=None):
    return warehouse_item_stock((item or w["feed"]).pk, (store or w["farm"].feed_store).pk)


def ledger_total(flock):
    return sum(LayerBirdLedger.objects.filter(flock=flock).values_list("quantity", flat=True))


class AmendTests(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=2000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.rec = post(LayerDailyRecord.objects.create(
            date=D, flock=self.w["flock"], shed=self.w["shed_a"], mortality=8, culls=2), self.admin)

    def _edit(self, obj, data, reason="Count was wrong", name="daily_record", follow=False):
        body = dict(data)
        if reason is not None:
            body["amend_reason"] = reason
        return self.client.post(reverse(f"layer_{name}_edit", args=[obj.pk]), body, follow=follow)

    def _record_data(self, **over):
        data = {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                "mortality": 8, "culls": 2}
        data.update(over)
        return data

    # -- the happy path -----------------------------------------------------------
    def test_editing_a_posted_record_corrects_the_birds_and_keeps_it_posted(self):
        self.assertEqual(self.w["flock"].live_birds(), 5990)
        resp = self._edit(self.rec, self._record_data(mortality=3, culls=1))
        self.assertEqual(resp.status_code, 302)
        self.rec.refresh_from_db()
        self.assertEqual((self.rec.status, self.rec.mortality, self.rec.culls), (WorkflowDocument.POSTED, 3, 1))
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 4)

    def test_the_old_ledger_rows_are_kept_and_a_reversal_is_appended(self):
        before = LayerBirdLedger.objects.filter(flock=self.w["flock"]).count()
        original_ids = list(LayerBirdLedger.objects.filter(flock=self.w["flock"]).values_list("id", flat=True))
        self._edit(self.rec, self._record_data(mortality=3, culls=0))
        rows = LayerBirdLedger.objects.filter(flock=self.w["flock"])
        self.assertTrue(set(original_ids) <= set(rows.values_list("id", flat=True)))
        self.assertGreater(rows.count(), before)
        self.assertTrue(rows.filter(is_reversal=True).exists())
        self.assertEqual(ledger_total(self.w["flock"]), 6000 - 3)

    def test_a_correction_is_logged_with_who_why_and_what_changed(self):
        self._edit(self.rec, self._record_data(mortality=3), reason="Miscounted the dead")
        log = LayerDocumentLog.objects.get()
        self.assertEqual((log.action, log.doc_type, log.doc_id, log.reason, log.user),
                         ("edited", DAILY_RECORD, self.rec.pk, "Miscounted the dead", self.admin))
        self.assertIn("8", log.detail)
        self.assertIn("3", log.detail)
        resp = self.client.get(reverse("layer_daily_record_detail", args=[self.rec.pk]))
        self.assertContains(resp, "Change history")
        self.assertContains(resp, "Miscounted the dead")

    def test_a_reason_is_required_and_nothing_changes_without_one(self):
        resp = self._edit(self.rec, self._record_data(mortality=3), reason="  ", follow=True)
        self.assertContains(resp, "Give a reason")
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.mortality, 8)
        self.assertEqual(self.w["flock"].live_birds(), 5990)
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_saving_with_no_change_does_nothing(self):
        before = LayerBirdLedger.objects.count()
        resp = self._edit(self.rec, self._record_data(narration=self.rec.narration), follow=True)
        self.assertContains(resp, "Nothing was changed")
        self.assertEqual(LayerBirdLedger.objects.count(), before)
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_the_edit_form_for_a_posted_document_asks_for_a_reason(self):
        resp = self.client.get(reverse("layer_daily_record_edit", args=[self.rec.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "is posted")
        self.assertContains(resp, 'name="amend_reason"')
        self.assertNotContains(resp, "Save &amp; post")

    # -- a refused correction changes nothing -------------------------------------------
    def test_a_correction_the_position_cannot_support_changes_nothing(self):
        before = (LayerBirdLedger.objects.count(), ledger_total(self.w["flock"]))
        resp = self._edit(self.rec, self._record_data(mortality=99999), follow=True)
        self.assertContains(resp, "cannot be removed")
        self.rec.refresh_from_db()
        self.assertEqual((self.rec.status, self.rec.mortality), (WorkflowDocument.POSTED, 8))
        self.assertEqual((LayerBirdLedger.objects.count(), ledger_total(self.w["flock"])), before)
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_a_cancelled_or_draft_document_is_not_edited_this_way(self):
        draft = LayerDailyRecord.objects.create(date=date(2026, 3, 11), flock=self.w["flock"],
                                                shed=self.w["shed_a"], mortality=1)
        with self.assertRaises(ValidationError):
            workflow.amend(draft, self.admin, "why", lambda: None)
        done = workflow.transition(self.rec, "cancel", self.admin, reason="oops")
        with self.assertRaises(ValidationError):
            workflow.amend(done, self.admin, "why", lambda: None)

    # -- stock-moving documents -----------------------------------------------------
    def test_editing_posted_feed_reissues_the_stock_at_the_new_quantity(self):
        feed = post(LayerFeedConsumption.objects.create(
            date=D, flock=self.w["flock"], shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=300), self.admin)
        self.assertEqual(stock(self.w), Decimal("1700"))
        resp = self._edit(feed, {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                                 "item": self.w["feed"].pk, "quantity_kg": "200"}, name="feed_consumption")
        self.assertEqual(resp.status_code, 302)
        feed.refresh_from_db()
        self.assertEqual((feed.status, feed.quantity_kg), (WorkflowDocument.POSTED, Decimal("200")))
        self.assertEqual(stock(self.w), Decimal("1800"))
        kinds = list(feed.stock_links().values_list("kind", flat=True))
        self.assertEqual(kinds, ["issue", "reversal", "issue"])                  # the trail is kept

    def test_a_correction_the_store_cannot_cover_changes_no_stock(self):
        feed = post(LayerFeedConsumption.objects.create(
            date=D, flock=self.w["flock"], shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=300), self.admin)
        links = LayerStockLink.objects.count()
        resp = self._edit(feed, {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                                 "item": self.w["feed"].pk, "quantity_kg": "99999"}, name="feed_consumption",
                          follow=True)
        self.assertContains(resp, "Not enough stock")
        feed.refresh_from_db()
        self.assertEqual(feed.quantity_kg, Decimal("300"))
        self.assertEqual(stock(self.w), Decimal("1700"))
        self.assertEqual(LayerStockLink.objects.count(), links)

    def test_posted_placement_is_corrected_and_the_flock_count_follows(self):
        fresh = housed_world()                                     # no deaths yet in this flock
        placement = LayerPlacement.objects.get(flock=fresh["flock"])
        self.client.post(reverse("layer_placement_edit", args=[placement.pk]), {
            "date": "2026-03-02", "flock": fresh["flock"].pk, "kind": "receipt", "receipt": placement.receipt_id,
            "shed": fresh["shed_a"].pk, "quantity": 5500, "amend_reason": "Miscounted on arrival"})
        placement.refresh_from_db()
        self.assertEqual((placement.status, placement.quantity), (WorkflowDocument.POSTED, 5500))
        self.assertEqual(fresh["flock"].live_birds(), 5500)

    def test_a_placement_cannot_be_taken_back_below_the_birds_that_have_died(self):
        placement = LayerPlacement.objects.get(flock=self.w["flock"])    # 6,000 placed, 10 since lost
        resp = self._edit(placement, {"date": "2026-03-02", "flock": self.w["flock"].pk, "kind": "receipt",
                                      "receipt": placement.receipt_id, "shed": self.w["shed_a"].pk,
                                      "quantity": 5500}, name="placement", follow=True)
        self.assertContains(resp, "cancelling would remove")
        placement.refresh_from_db()
        self.assertEqual(placement.quantity, 6000)
        self.assertEqual(self.w["flock"].live_birds(), 5990)

    def test_a_receipt_whose_birds_were_placed_cannot_be_edited(self):
        receipt = LayerChickReceipt.objects.get(flock=self.w["flock"])
        before = receipt.qty_received
        resp = self._edit(receipt, {"date": "2026-03-01", "flock": self.w["flock"].pk,
                                    "supplier": self.w["supplier"].pk, "qty_received": 9000, "free_qty": 100,
                                    "initial_mortality": 50, "rate": "38.50"}, name="chick_receipt", follow=True)
        self.assertContains(resp, "have been placed")
        receipt.refresh_from_db()
        self.assertEqual(receipt.qty_received, before)

    # -- rights -----------------------------------------------------------------------
    def _clerk(self, workflow_edit=False, workflow_delete=False, tab_edit=True, tab_delete=True):
        group = Group.objects.create(name=f"Clerks {Group.objects.count()}")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True,
                                          can_edit=tab_edit, can_delete=tab_delete)
        if workflow_edit or workflow_delete:
            LayerWorkflowPermission.objects.create(group=group, doc_type=DAILY_RECORD,
                                                   can_edit=workflow_edit, can_delete=workflow_delete)
        user = plain_user(f"clerk{group.pk}", [group])
        self.client.force_login(user)
        return user

    def test_without_the_workflow_right_a_posted_document_cannot_be_edited(self):
        self._clerk()
        resp = self.client.get(reverse("layer_daily_record_edit", args=[self.rec.pk]), follow=True)
        self.assertContains(resp, "do not have the right to edit a posted document")
        self._edit(self.rec, self._record_data(mortality=3))
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.mortality, 8)

    def test_the_tab_right_alone_is_not_enough_and_neither_is_the_workflow_right_alone(self):
        self._clerk(workflow_edit=True, tab_edit=False)
        self._edit(self.rec, self._record_data(mortality=3))
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.mortality, 8)

    def test_with_both_rights_a_clerk_can_correct_a_posted_document(self):
        self._clerk(workflow_edit=True)
        self._edit(self.rec, self._record_data(mortality=3))
        self.rec.refresh_from_db()
        self.assertEqual(self.rec.mortality, 3)

    def test_the_controls_show_only_to_those_who_hold_the_rights(self):
        url = reverse("layer_daily_record_detail", args=[self.rec.pk])
        html = self.client.get(url).content.decode()
        self.assertIn(reverse("layer_daily_record_edit", args=[self.rec.pk]), html)
        self.assertIn("Delete this posted entry", html)
        self._clerk()
        html = self.client.get(url).content.decode()
        self.assertNotIn(reverse("layer_daily_record_edit", args=[self.rec.pk]), html)
        self.assertNotIn("Delete this posted entry", html)

    def test_the_list_offers_edit_on_a_posted_row_to_those_who_may(self):
        edit = reverse("layer_daily_record_edit", args=[self.rec.pk])
        self.assertContains(self.client.get(reverse("layer_daily_record_list")), edit)
        self._clerk()
        self.assertNotContains(self.client.get(reverse("layer_daily_record_list")), edit)

    def test_the_list_offers_delete_on_a_posted_row_only_to_those_who_may(self):
        delete = reverse("layer_daily_record_delete", args=[self.rec.pk])
        self.assertContains(self.client.get(reverse("layer_daily_record_list")), delete)
        self._clerk(workflow_edit=True)                          # may edit posted, may not delete posted
        self.assertNotContains(self.client.get(reverse("layer_daily_record_list")), delete)
        self._clerk(workflow_delete=True)
        self.assertContains(self.client.get(reverse("layer_daily_record_list")), delete)

    def test_the_settings_page_saves_the_edit_and_delete_rights(self):
        group = Group.objects.create(name="Supervisors")
        resp = self.client.get(reverse("layer_workflow_settings"))
        self.assertContains(resp, "Edit posted")
        self.assertContains(resp, "Delete posted")
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "access", "group": group.pk,
            f"wf_{DAILY_RECORD}_edit": "on", f"wf_{DAILY_RECORD}_delete": "on"})
        perm = LayerWorkflowPermission.objects.get(group=group, doc_type=DAILY_RECORD)
        self.assertTrue(perm.can_edit and perm.can_delete)
        self.assertFalse(perm.can_post)


class DeleteTests(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=2000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.rec = post(LayerDailyRecord.objects.create(
            date=D, flock=self.w["flock"], shed=self.w["shed_a"], mortality=8, culls=2), self.admin)

    def _delete(self, obj, name="daily_record", reason="Entered twice", follow=False):
        body = {} if reason is None else {"reason": reason}
        return self.client.post(reverse(f"layer_{name}_delete", args=[obj.pk]), body, follow=follow)

    def test_deleting_a_posted_record_restores_the_birds_and_removes_it(self):
        resp = self._delete(self.rec)
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(LayerDailyRecord.objects.filter(pk=self.rec.pk).exists())
        self.assertEqual(self.w["flock"].live_birds(), 6000)

    def test_the_ledger_keeps_the_original_and_the_reversal(self):
        movement = LayerBirdLedger.objects.filter(movement_type__in=["mortality", "culling"])
        self.assertEqual(movement.count(), 2)
        self._delete(self.rec)
        self.assertEqual(movement.count(), 4)
        self.assertEqual(movement.filter(is_reversal=True).count(), 2)
        self.assertEqual(sum(movement.values_list("quantity", flat=True)), 0)

    def test_the_log_remembers_the_number_and_what_it_held(self):
        number = self.rec.record_no
        self._delete(self.rec, reason="Entered twice")
        log = LayerDocumentLog.objects.get()
        self.assertEqual((log.action, log.doc_no, log.reason, log.status_before),
                         ("deleted", number, "Entered twice", "posted"))
        self.assertIn("Mortality: 8", log.detail)

    def test_a_reason_is_required_to_delete(self):
        self._delete(self.rec, reason="")
        self.assertTrue(LayerDailyRecord.objects.filter(pk=self.rec.pk).exists())
        self.assertEqual(self.w["flock"].live_birds(), 5990)

    def test_a_flock_page_still_renders_after_a_source_document_is_deleted(self):
        self._delete(self.rec)
        resp = self.client.get(reverse("layer_flock_detail", args=[self.w["flock"].pk]))
        self.assertEqual(resp.status_code, 200)

    def test_deleting_posted_feed_gives_the_stock_back(self):
        feed = post(LayerFeedConsumption.objects.create(
            date=D, flock=self.w["flock"], shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=300), self.admin)
        self.assertEqual(stock(self.w), Decimal("1700"))
        self._delete(feed, name="feed_consumption")
        self.assertFalse(LayerFeedConsumption.objects.filter(pk=feed.pk).exists())
        self.assertEqual(stock(self.w), Decimal("2000"))
        self.assertEqual(LayerStockLink.objects.filter(kind="reversal").count(), 1)   # the trail stays

    def test_a_cancelled_document_can_be_deleted_too(self):
        done = workflow.transition(self.rec, "cancel", self.admin, reason="oops")
        self._delete(done)
        self.assertFalse(LayerDailyRecord.objects.filter(pk=self.rec.pk).exists())
        self.assertEqual(self.w["flock"].live_birds(), 6000)                          # no second reversal

    def test_a_receipt_with_placed_birds_cannot_be_deleted(self):
        receipt = LayerChickReceipt.objects.get(flock=self.w["flock"])
        resp = self._delete(receipt, name="chick_receipt", follow=True)
        self.assertContains(resp, "have been placed")
        self.assertTrue(LayerChickReceipt.objects.filter(pk=receipt.pk).exists())

    def test_a_refused_delete_leaves_everything_as_it_was(self):
        placement = LayerPlacement.objects.get(flock=self.w["flock"])
        before = LayerBirdLedger.objects.count()
        resp = self._delete(placement, name="placement", follow=True)       # 5,990 left; cannot take 6,000 out
        self.assertContains(resp, "cancelling would remove")
        self.assertTrue(LayerPlacement.objects.filter(pk=placement.pk).exists())
        self.assertEqual(LayerBirdLedger.objects.count(), before)
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_without_the_delete_right_nothing_is_deleted(self):
        group = Group.objects.create(name="Clerks")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True,
                                          can_edit=True, can_delete=True)
        self.client.force_login(plain_user("clerk", [group]))
        self._delete(self.rec)
        self.assertTrue(LayerDailyRecord.objects.filter(pk=self.rec.pk).exists())
        LayerWorkflowPermission.objects.create(group=group, doc_type=DAILY_RECORD, can_delete=True)
        self._delete(self.rec)
        self.assertFalse(LayerDailyRecord.objects.filter(pk=self.rec.pk).exists())

    def test_a_posted_document_still_cannot_be_deleted_directly(self):
        with self.assertRaises(ValidationError):
            self.rec.delete()

    def test_a_draft_is_still_deleted_the_ordinary_way(self):
        draft = LayerDailyRecord.objects.create(date=date(2026, 3, 11), flock=self.w["flock"],
                                                shed=self.w["shed_a"], mortality=1)
        self._delete(draft, reason=None)
        self.assertFalse(LayerDailyRecord.objects.filter(pk=draft.pk).exists())
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_the_log_cannot_be_rewritten(self):
        self._delete(self.rec)
        log = LayerDocumentLog.objects.get()
        log.reason = "changed"
        with self.assertRaises(ValidationError):
            log.save()
        with self.assertRaises(ValidationError):
            log.delete()


class EggCorrectionTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        flock, shed = self.w["flock"], self.w["shed_a"]
        post(LayerDailyRecord.objects.create(date=D, flock=flock, shed=shed, mortality=10, culls=5), self.admin)
        self.coll = post(LayerEggCollection.objects.create(
            date=D, flock=flock, shed=shed, round=self.w["morning"], good=3000, dirty=100), self.admin)

    def _held(self):
        return warehouse_item_stock(self.w["ungraded"].pk, self.w["egg_store"].pk)

    def _collection_data(self, **over):
        data = {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                "round": self.w["morning"].pk, "good": 3000, "dirty": 100, "floor": 0, "double_yolk": 0,
                "cracked": 0, "broken": 0, "soft_shell": 0, "abnormal": 0, "rejected": 0,
                "amend_reason": "Recount"}
        data.update(over)
        return data

    def test_editing_a_posted_collection_restocks_the_corrected_eggs(self):
        self.assertEqual(self._held(), Decimal("3100"))
        self.client.post(reverse("layer_egg_collection_edit", args=[self.coll.pk]),
                         self._collection_data(good=2800))
        self.coll.refresh_from_db()
        self.assertEqual((self.coll.status, self.coll.good), (WorkflowDocument.POSTED, 2800))
        self.assertEqual(self._held(), Decimal("2900"))

    def test_a_collection_already_graded_cannot_be_changed_or_deleted(self):
        g = LayerEggGrading.objects.create(date=D, farm=self.w["farm"], ungraded_used=3100)
        LayerEggGradingLine.objects.create(grading=g, grade=self.w["grades"]["M"], quantity=3100)
        post(g, self.admin)
        resp = self.client.post(reverse("layer_egg_collection_edit", args=[self.coll.pk]),
                                self._collection_data(good=2800), follow=True)
        self.assertContains(resp, "already been used")
        resp = self.client.post(reverse("layer_egg_collection_delete", args=[self.coll.pk]),
                                {"reason": "x"}, follow=True)
        self.assertContains(resp, "already been used")
        self.coll.refresh_from_db()
        self.assertEqual(self.coll.good, 3000)
        self.assertEqual(self._held(), Decimal("0"))
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_editing_a_posted_grading_replaces_its_lines_and_stock(self):
        g = LayerEggGrading.objects.create(date=D, farm=self.w["farm"], ungraded_used=3100)
        LayerEggGradingLine.objects.create(grading=g, grade=self.w["grades"]["M"], quantity=3100)
        g = post(g, self.admin)
        m, l = self.w["grades"]["M"], self.w["grades"]["L"]
        resp = self.client.post(reverse("layer_egg_grading_edit", args=[g.pk]), {
            "date": "2026-03-10", "farm": self.w["farm"].pk, "ungraded_used": 3100, "wastage": 100,
            f"grade_{m.pk}": 1000, f"grade_{l.pk}": 2000, "amend_reason": "Re-weighed"})
        self.assertEqual(resp.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.status, WorkflowDocument.POSTED)
        self.assertEqual(sorted(x.quantity for x in g.lines.all()), [1000, 2000])
        self.assertEqual(warehouse_item_stock(m.item_id, self.w["egg_store"].pk), Decimal("1000"))
        self.assertEqual(warehouse_item_stock(l.item_id, self.w["egg_store"].pk), Decimal("2000"))
        self.assertEqual(self._held(), Decimal("0"))
        self.assertEqual(LayerDocumentLog.objects.get().doc_type, EGG_GRADING)

    def test_deleting_a_posted_collection_takes_the_eggs_back_out(self):
        self.client.post(reverse("layer_egg_collection_delete", args=[self.coll.pk]), {"reason": "Duplicate"})
        self.assertFalse(LayerEggCollection.objects.filter(pk=self.coll.pk).exists())
        self.assertEqual(self._held(), Decimal("0"))
