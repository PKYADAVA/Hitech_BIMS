"""Receipt -> placement -> bird ledger, and the approval workflow around them."""
from datetime import date

from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.test import TestCase

from layer import workflow
from layer.models import (LayerBirdLedger, LayerFlock, LayerPlacement,
                          LayerWorkflowConfig, LayerWorkflowPermission, WorkflowDocument)
from layer.services import flock as flock_svc
from layer.tests.factories import (make_placement, make_receipt, make_world, plain_user,
                                   post, superuser)


class PlacementPostingTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.w = make_world(capacity=6000)
        self.receipt = post(make_receipt(self.w, qty=10000, free=100, dead=50), self.admin)  # 10,050 live

    def test_partial_placement_across_two_sheds_reconciles(self):
        post(make_placement(self.w, self.receipt, self.w["shed_a"], 6000), self.admin)
        post(make_placement(self.w, self.receipt, self.w["shed_b"], 4050), self.admin)
        flock = LayerFlock.objects.get(pk=self.w["flock"].pk)

        self.assertEqual(flock.live_birds(), 10050)
        self.assertEqual(flock.birds_housed(), 10050)
        self.assertEqual(flock.status, LayerFlock.ACTIVE)
        self.assertEqual(self.receipt.unplaced_birds(), 0)
        # allocations, per-shed totals and the flock total are the same number
        alloc = {a["shed"].pk: a["birds"] for a in flock_svc.flock_allocations(flock)}
        self.assertEqual(alloc, {self.w["shed_a"].pk: 6000, self.w["shed_b"].pk: 4050})
        self.assertEqual(sum(alloc.values()), flock.live_birds())
        self.assertEqual(flock_svc.shed_birds(self.w["shed_a"].pk), 6000)

    def test_cannot_place_more_than_the_receipt_holds(self):
        post(make_placement(self.w, self.receipt, self.w["shed_a"], 6000), self.admin)
        over = make_placement(self.w, self.receipt, self.w["shed_b"], 4051)
        over = workflow.transition(over, "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "left to place"):
            workflow.transition(over, "post", self.admin)
        self.assertEqual(self.w["flock"].live_birds(), 6000)

    def test_cannot_exceed_shed_capacity(self):
        post(make_placement(self.w, self.receipt, self.w["shed_a"], 6000), self.admin)
        extra = make_placement(self.w, self.receipt, self.w["shed_a"], 100)
        extra = workflow.transition(extra, "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "exceed its capacity"):
            workflow.transition(extra, "post", self.admin)

    def test_failed_post_leaves_no_ledger_trace(self):
        p = workflow.transition(make_placement(self.w, self.receipt, self.w["shed_a"], 7000),
                                "submit", self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(p, "post", self.admin)
        p.refresh_from_db()
        self.assertEqual(p.status, WorkflowDocument.SUBMITTED)
        self.assertFalse(LayerBirdLedger.objects.exists())

    def test_receipt_must_be_posted_before_placement(self):
        draft = make_receipt(self.w, on=date(2026, 3, 5))
        p = make_placement(self.w, draft, self.w["shed_a"], 100)
        p = workflow.transition(p, "submit", self.admin)
        with self.assertRaisesMessage(ValidationError, "must be posted"):
            workflow.transition(p, "post", self.admin)

    def test_shed_must_belong_to_the_flocks_farm(self):
        other = make_world()
        p = make_placement(self.w, self.receipt, other["shed_a"], 100)
        with self.assertRaises(ValidationError):
            p.full_clean()

    def test_opening_balance_flock_needs_no_receipt(self):
        flock = LayerFlock.objects.create(name="OPEN-1", farm=self.w["farm"], breed=self.w["breed"],
                                          is_opening_balance=True, hatch_date=date(2025, 11, 1))
        p = LayerPlacement.objects.create(date=date(2026, 4, 1), flock=flock, kind="opening",
                                          shed=self.w["shed_b"], quantity=3000)
        post(p, self.admin)
        flock.refresh_from_db()
        self.assertEqual(flock.live_birds(), 3000)
        self.assertEqual(flock.ledger.get().movement_type, LayerBirdLedger.OPENING)

    def test_opening_placement_refused_for_an_ordinary_flock(self):
        p = LayerPlacement(date=date(2026, 4, 1), flock=self.w["flock"], kind="opening",
                           shed=self.w["shed_a"], quantity=10)
        with self.assertRaises(ValidationError):
            p.full_clean()


class CancellationTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.w = make_world()
        self.receipt = post(make_receipt(self.w), self.admin)
        self.placement = post(make_placement(self.w, self.receipt, self.w["shed_a"], 4000), self.admin)

    def test_cancel_writes_reversal_and_nets_to_zero(self):
        workflow.transition(self.placement, "cancel", self.admin, reason="Wrong shed")
        rows = list(LayerBirdLedger.objects.order_by("id"))
        self.assertEqual([r.quantity for r in rows], [4000, -4000])
        self.assertEqual([r.is_reversal for r in rows], [False, True])
        flock = LayerFlock.objects.get(pk=self.w["flock"].pk)
        self.assertEqual(flock.live_birds(), 0)
        self.assertEqual(flock.status, LayerFlock.PLANNED)       # no birds on the farm any more
        self.assertEqual(self.receipt.unplaced_birds(), self.receipt.net_birds)

    def test_cancel_needs_a_reason(self):
        with self.assertRaises(ValidationError):
            workflow.transition(self.placement, "cancel", self.admin, reason="  ")

    def test_cannot_cancel_a_receipt_whose_birds_are_placed(self):
        with self.assertRaisesMessage(ValidationError, "Cancel those placements first"):
            workflow.transition(self.receipt, "cancel", self.admin, reason="Mistake")
        workflow.transition(self.placement, "cancel", self.admin, reason="Mistake")
        done = workflow.transition(self.receipt, "cancel", self.admin, reason="Mistake")
        self.assertEqual(done.status, WorkflowDocument.CANCELLED)

    def test_cannot_post_twice(self):
        with self.assertRaises(ValidationError):
            workflow.transition(self.placement, "post", self.admin)

    def test_birds_removed_by_later_events_block_cancellation(self):
        # A later event (mortality, built in Phase 2) has taken birds out.
        from django.contrib.contenttypes.models import ContentType
        LayerBirdLedger.objects.create(
            date=date(2026, 3, 10), flock=self.w["flock"], shed=self.w["shed_a"], quantity=-3900,
            movement_type=LayerBirdLedger.PLACEMENT, source_content_type=ContentType.objects.get_for_model(LayerPlacement),
            source_object_id=self.placement.pk)
        with self.assertRaisesMessage(ValidationError, "Only 100 birds"):
            workflow.transition(self.placement, "cancel", self.admin, reason="Late")


class ImmutabilityTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.w = make_world()

    def test_posted_document_cannot_be_edited_in_place(self):
        r = post(make_receipt(self.w), self.admin)
        r.qty_received = 99999
        with self.assertRaisesMessage(ValidationError, "can no longer be edited"):
            r.save()
        r.refresh_from_db()
        self.assertEqual(r.qty_received, 10000)

    def test_only_a_draft_can_be_deleted(self):
        r = post(make_receipt(self.w), self.admin)
        with self.assertRaises(ValidationError):
            r.delete()
        make_receipt(self.w, on=date(2026, 3, 9)).delete()   # a draft is fine

    def test_ledger_rows_are_append_only(self):
        r = post(make_receipt(self.w), self.admin)
        post(make_placement(self.w, r, self.w["shed_a"], 100), self.admin)
        row = LayerBirdLedger.objects.get()
        row.quantity = 5
        with self.assertRaises(ValidationError):
            row.save()
        with self.assertRaises(ValidationError):
            row.delete()


class ApprovalStepTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.w = make_world()
        self.cfg = LayerWorkflowConfig.for_doc("chick_receipt")

    def _receipt(self):
        return make_receipt(self.w)

    def test_optional_steps_are_skipped_when_not_required(self):
        r = workflow.transition(self._receipt(), "submit", self.admin)
        self.assertIn("post", workflow.available_actions(r, self.admin))
        self.assertNotIn("verify", workflow.available_actions(r, self.admin))

    def test_verify_then_approve_then_post_when_both_required(self):
        self.cfg.require_verify = self.cfg.require_approve = True
        self.cfg.save()
        r = workflow.transition(self._receipt(), "submit", self.admin)
        with self.assertRaises(ValidationError):                 # cannot jump the queue
            workflow.transition(r, "post", self.admin)
        r = workflow.transition(r, "verify", self.admin)
        with self.assertRaises(ValidationError):
            workflow.transition(r, "post", self.admin)
        r = workflow.transition(r, "approve", self.admin)
        r = workflow.transition(r, "post", self.admin)
        self.assertEqual(r.status, WorkflowDocument.POSTED)
        self.assertIsNotNone(r.verified_at)
        self.assertEqual(r.approved_by, self.admin)

    def test_approve_without_verify_goes_straight_from_submitted(self):
        self.cfg.require_approve = True
        self.cfg.save()
        r = workflow.transition(self._receipt(), "submit", self.admin)
        r = workflow.transition(r, "approve", self.admin)
        r = workflow.transition(r, "post", self.admin)
        self.assertEqual(r.status, WorkflowDocument.POSTED)

    def test_reject_returns_to_draft_with_reason_and_clears_stamps(self):
        r = workflow.transition(self._receipt(), "submit", self.admin)
        r = workflow.transition(r, "reject", self.admin, reason="Rate looks wrong")
        self.assertEqual(r.status, WorkflowDocument.DRAFT)
        self.assertEqual(r.reject_reason, "Rate looks wrong")
        self.assertIsNone(r.submitted_at)
        r.rate = 40
        r.save()                                                  # a draft is editable again

    def test_submit_validates_the_document(self):
        r = self._receipt()
        type(r).objects.filter(pk=r.pk).update(initial_mortality=0)
        r.refresh_from_db()
        r.hatch_date = date(2026, 12, 1)                          # after the receipt date
        r.save()
        with self.assertRaises(ValidationError):
            workflow.transition(r, "submit", self.admin)


class WorkflowPermissionTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.w = make_world()
        self.group = Group.objects.create(name="Farm clerks")
        self.clerk = plain_user("clerk", [self.group])

    def test_closed_by_default_for_non_admins(self):
        r = make_receipt(self.w)
        with self.assertRaises(PermissionDenied):
            workflow.transition(r, "submit", self.clerk)
        self.assertEqual(workflow.available_actions(r, self.clerk), [])

    def test_a_grant_opens_exactly_that_step(self):
        LayerWorkflowPermission.objects.create(group=self.group, doc_type="chick_receipt", can_submit=True)
        r = workflow.transition(make_receipt(self.w), "submit", self.clerk)
        with self.assertRaises(PermissionDenied):
            workflow.transition(r, "post", self.clerk)

    def test_a_grant_on_one_document_type_does_not_leak_to_another(self):
        LayerWorkflowPermission.objects.create(group=self.group, doc_type="placement", can_submit=True)
        with self.assertRaises(PermissionDenied):
            workflow.transition(make_receipt(self.w), "submit", self.clerk)

    def test_anonymous_has_no_rights(self):
        from django.contrib.auth.models import AnonymousUser
        self.assertFalse(workflow.can(AnonymousUser(), "chick_receipt", "submit"))

    def test_unknown_action_is_rejected(self):
        with self.assertRaises(ValueError):
            workflow.can(self.admin, "chick_receipt", "teleport")
