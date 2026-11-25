"""Bird-count arithmetic for flocks and sheds.

Every count is a sum over ``LayerBirdLedger``; nothing here stores a number.
"""
from django.db.models import Sum

from layer.models import LayerBirdLedger, LayerFlock, LayerShed


def closing_birds(opening, transfers_in=0, transfers_out=0, mortality=0, culling=0):
    """Opening + transfers in - transfers out - mortality - culling."""
    return opening + transfers_in - transfers_out - mortality - culling


def shed_birds(shed_id, as_of=None):
    qs = LayerBirdLedger.objects.filter(shed_id=shed_id)
    if as_of:
        qs = qs.filter(date__lte=as_of)
    return qs.aggregate(t=Sum("quantity"))["t"] or 0


def flock_allocations(flock, as_of=None):
    """Live birds per shed for one flock, sheds holding none left out."""
    qs = flock.ledger.all()
    if as_of:
        qs = qs.filter(date__lte=as_of)
    rows = list(qs.values("shed_id").annotate(birds=Sum("quantity")).order_by("shed_id"))
    sheds = LayerShed.objects.select_related("farm").in_bulk([r["shed_id"] for r in rows])
    return [{"shed": sheds[r["shed_id"]], "birds": r["birds"]} for r in rows if r["birds"]]


def lock_flock_and_shed(flock_id, shed_id):
    """Row-lock both, in a fixed order so two postings cannot deadlock."""
    LayerFlock.objects.select_for_update().get(pk=flock_id)
    LayerShed.objects.select_for_update().get(pk=shed_id)


def refresh_flock_status(flock):
    """Planned until birds are on the farm, Active while they are."""
    if flock.status == LayerFlock.CLOSED:
        return
    wanted = LayerFlock.ACTIVE if flock.birds_housed() > 0 else LayerFlock.PLANNED
    if flock.status != wanted:
        LayerFlock.objects.filter(pk=flock.pk).update(status=wanted)
        flock.status = wanted
