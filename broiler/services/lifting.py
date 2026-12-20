"""Ready Bird Lifting — the rules that move a challan through its statuses.

Posting is the one step that matters to stock, so it lives here, in one place,
and runs as one transaction:

* the challan and its batch are locked, so two phones posting against the same
  flock cannot both see the birds as available;
* totals are recomputed from the weighment rows, never trusted from the client;
* a second post of the same challan changes nothing — a phone retrying after a
  dropped connection gets the posted challan back, not a second deduction;
* once posted the challan and its weighments are read-only (see the guards in
  ``broiler.lifting_models``).

There is no separate bird stock ledger or bird costing entry to write: the live
flock is placed - mortality - culls - sold (``broiler.views._flock_counts``), and
a posted challan that no Bird Sale has taken over yet counts as sold there.
Linking the Bird Sale (``link_bird_sale``) hands those birds to the invoice.
"""
from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from broiler.models import BroilerBatch, LiftingChallan, LiftingLog

#: Posting needs the supervisor's signature on the challan. One switch, in case
#: a branch is allowed to post without it.
REQUIRE_SIGNATURE = True


class LiftingError(ValidationError):
    """A rule of the lifting workflow, worded for the person at the farm."""


def log(challan, action, user=None, detail=""):
    LiftingLog.objects.create(challan=challan, action=action, detail=detail[:255],
                              user=user if getattr(user, "pk", None) else None)


def available_birds(batch, challan=None):
    """Live birds in the batch right now.

    A challan that is still open has taken nothing yet, so it needs no
    exclusion; a posted one is already inside the figure.
    """
    from broiler.views import _flock_counts

    return _flock_counts(batch)["live"]


def stock_snapshot(farm_id, batch_id=None):
    """What the Start Lifting / Confirmation screens show about the flock."""
    from broiler.views import _flock_counts, placement_context

    ctx = placement_context(farm_id, None, batch_id)
    batch = ctx["batch"]
    counts = _flock_counts(batch)
    return {
        "batch": batch.id if batch else None,
        "batch_name": batch.batch_name if batch else "",
        "shed": batch.shed_id if batch else None,
        "shed_name": str(batch.shed) if batch and batch.shed_id else "",
        "age_days": ctx["age_days"],
        "placed": counts["placed"],
        "available_birds": counts["live"],
    }


def feed_balance(farm_id, on_date=None):
    """Feed on hand at the farm, per feed item, from Inventory's own balance."""
    from broiler.views import feed_items
    from inventory.services.item_summary import farm_receipts_balance

    rows = []
    for item in feed_items():
        bal = farm_receipts_balance(farm_id, item.id, on_date)
        if bal:
            rows.append({"item": item.id, "name": item.description, "balance": str(bal)})
    return rows


def start(challan, user=None):
    """Draft -> In Progress, and the lifting clock starts."""
    with transaction.atomic():
        challan = LiftingChallan.objects.select_for_update().get(pk=challan.pk)
        if challan.status == LiftingChallan.STATUS_DRAFT:
            challan.status = LiftingChallan.STATUS_IN_PROGRESS
            challan.lift_start = challan.lift_start or timezone.now()
            challan.save(update_fields=["status", "lift_start", "updated_at"])
            log(challan, "start", user)
    return challan


def finish(challan, user=None):
    """Weighing is over: -> Pending Confirmation."""
    with transaction.atomic():
        challan = LiftingChallan.objects.select_for_update().get(pk=challan.pk)
        if not challan.is_open:
            raise LiftingError("This challan is %s." % challan.get_status_display().lower())
        challan.recompute_totals()
        challan.refresh_from_db()
        if not challan.total_birds:
            raise LiftingError("Record at least one weighment before finishing.")
        challan.status = LiftingChallan.STATUS_PENDING
        challan.lift_start = challan.lift_start or timezone.now()
        challan.lift_end = challan.lift_end or timezone.now()
        challan.save(update_fields=["status", "lift_start", "lift_end", "updated_at"])
        log(challan, "finish", user, "%d birds, %s kg" % (challan.total_birds, challan.total_weight))
    return challan


def cancel(challan, user=None, reason=""):
    with transaction.atomic():
        challan = LiftingChallan.objects.select_for_update().get(pk=challan.pk)
        if challan.status == LiftingChallan.STATUS_POSTED:
            raise LiftingError("A posted challan cannot be cancelled here — it has already taken birds off the flock.")
        if challan.status != LiftingChallan.STATUS_CANCELLED:
            challan.status = LiftingChallan.STATUS_CANCELLED
            challan.save(update_fields=["status", "updated_at"])
            log(challan, "cancel", user, reason)
    return challan


def post(challan, user=None, expected=None):
    """Confirm & Post. Returns ``(challan, already_posted)``.

    ``expected`` is the ``(birds, weight)`` the supervisor verified on the phone. If the server's
    own total no longer matches — a row added from another device, say — nothing is posted and
    the phone is told to look again, rather than posting figures nobody checked.
    """
    with transaction.atomic():
        # Lock the challan row only: the batch is nullable, and Postgres will not lock the
        # nullable side of the join select_related would add.
        challan = LiftingChallan.objects.select_for_update(of=("self",)).get(pk=challan.pk)
        if challan.status == LiftingChallan.STATUS_POSTED:
            return challan, True
        if challan.status == LiftingChallan.STATUS_CANCELLED:
            raise LiftingError("A cancelled challan cannot be posted.")
        if not challan.batch_id:
            raise LiftingError("This challan has no batch — the farm has no open flock to lift from.")
        if challan.batch.broiler_farm_id != challan.farm_id:
            raise LiftingError("The batch does not belong to this farm.")

        # Serialise every post against this flock before reading its stock.
        BroilerBatch.objects.select_for_update().get(pk=challan.batch_id)

        challan.recompute_totals()
        challan.refresh_from_db()
        if not challan.total_birds or challan.total_weight <= 0:
            raise LiftingError("There is nothing to post: no birds or no weight recorded.")
        if expected is not None:
            exp_birds, exp_weight = expected
            if int(exp_birds) != challan.total_birds or Decimal(str(exp_weight)) != challan.total_weight:
                raise LiftingError(
                    "The weighments on the server (%d birds, %s kg) are not what was verified "
                    "(%s birds, %s kg). Open the challan and check them again."
                    % (challan.total_birds, challan.total_weight, exp_birds, exp_weight))
        if challan.sale_type == "customer" and not challan.customer_id:
            raise LiftingError("Choose the buyer before posting.")
        if not challan.vehicle.strip():
            raise LiftingError("Enter the vehicle number before posting.")

        ticks = challan.checklist or {}
        missing = [k for k in LiftingChallan.CHECKLIST_KEYS if not ticks.get(k)]
        if missing:
            raise LiftingError("Tick every item in the verification checklist before posting.")
        signed = challan.supervisor_signature or "supervisor" in (challan.paper_signatures or [])
        if REQUIRE_SIGNATURE and not signed:
            raise LiftingError("The supervisor's signature is required before posting.")

        available = available_birds(challan.batch)
        if challan.total_birds > available:
            raise LiftingError(
                "Only %d birds are left in this batch, but the challan lifts %d."
                % (available, challan.total_birds))

        now = timezone.now()
        challan.birds_before = available
        challan.birds_after = available - challan.total_birds
        challan.status = LiftingChallan.STATUS_POSTED
        challan.posted_at = now
        challan.posted_by = user if getattr(user, "pk", None) else None
        challan.lift_start = challan.lift_start or now
        challan.lift_end = challan.lift_end or now
        challan.save()
        log(challan, "post", user, "%d birds, %s kg, %d left" % (
            challan.total_birds, challan.total_weight, challan.birds_after))
    return challan, False


def was_reopened(challan):
    return challan.logs.filter(action="reopen").exists()


def reopen(challan, user=None, reason=""):
    """Posted -> In Progress, so a mistake can be corrected and the challan posted again.

    The birds go back to the flock the moment the status changes (the flock counts posted
    challans only). A reason is mandatory, and the figures being taken back are written to
    the log. Refused once a Bird Sale has been raised from the challan: the invoice has taken
    the birds over and must be dealt with on the Bird Sale itself.
    """
    reason = (reason or "").strip()
    if not reason:
        raise LiftingError("Give the reason for reopening this challan.")
    with transaction.atomic():
        challan = LiftingChallan.objects.select_for_update(of=("self",)).get(pk=challan.pk)
        if challan.status != LiftingChallan.STATUS_POSTED:
            raise LiftingError("Only a posted challan can be reopened.")
        if challan.bird_sale_id:
            raise LiftingError(
                "A Bird Sale (%s) has been raised from this challan. Change or cancel that sale first."
                % challan.bird_sale)
        was = "%d birds, %s kg, posted %s" % (
            challan.total_birds, challan.total_weight,
            timezone.localtime(challan.posted_at).strftime("%d-%m-%Y %H:%M") if challan.posted_at else "-")
        challan.status = LiftingChallan.STATUS_IN_PROGRESS
        challan.posted_at = None
        challan.posted_by = None
        challan.birds_before = None
        challan.birds_after = None
        challan.save()
        log(challan, "reopen", user, ("%s | was %s" % (reason, was)))
    return challan


def link_bird_sale(challan, sale, user=None):
    """The Bird Sale raised from a posted challan takes over its birds."""
    with transaction.atomic():
        challan = LiftingChallan.objects.select_for_update().get(pk=challan.pk)
        if challan.status != LiftingChallan.STATUS_POSTED:
            raise LiftingError("Only a posted challan can be invoiced.")
        if challan.bird_sale_id:
            raise LiftingError("This challan already has a Bird Sale (%s)." % challan.bird_sale)
        if sale.farm_id != challan.farm_id or sale.batch_id != challan.batch_id:
            raise LiftingError("The Bird Sale must be for the challan's own farm and batch.")
        challan.bird_sale = sale
        challan.save(update_fields=["bird_sale", "updated_at"])
        log(challan, "invoice", user, sale.sale_no)
    return challan
