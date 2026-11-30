"""Bird-count arithmetic for flocks and sheds.

Every count is a sum over ``LayerBirdLedger``; nothing here stores a number.
"""
from django.db.models import Q, Sum

from layer.models import LayerBirdLedger, LayerFarm, LayerFlock, LayerShed


def closing_birds(opening, transfers_in=0, transfers_out=0, mortality=0, culling=0):
    """Opening + transfers in - transfers out - mortality - culling."""
    return opening + transfers_in - transfers_out - mortality - culling


def shed_birds(shed_id, as_of=None):
    qs = LayerBirdLedger.objects.filter(shed_id=shed_id)
    if as_of:
        qs = qs.filter(date__lte=as_of)
    return qs.aggregate(t=Sum("quantity"))["t"] or 0


def shed_stats(shed_ids):
    """What each shed holds now, from the bird ledger: ``{shed id: {"live", "housed", "flocks"}}``.

    ``flocks`` lists only the flocks with birds in the shed, each with its live birds and its birds housed:
    placed or opened there, plus moved in, less moved out (reversals included). So the gap between housed and
    live is deaths, culls and sales; the sheds of a flock add up to the flock's birds housed instead of counting
    a moved bird twice; and a flock that has left does not pile up in the figure cycle after cycle.
    """
    ledger = LayerBirdLedger
    arrived_or_left = Q(movement_type__in=[ledger.PLACEMENT, ledger.OPENING, ledger.TRANSFER, ledger.FLOCK_MOVE])
    rows = list(ledger.objects.filter(shed_id__in=shed_ids).values("shed_id", "flock_id")
                .annotate(live=Sum("quantity"), housed=Sum("quantity", filter=arrived_or_left))
                .filter(live__gt=0).order_by("shed_id", "flock_id"))
    flocks = LayerFlock.objects.select_related("breed").in_bulk({r["flock_id"] for r in rows})
    out = {pk: {"live": 0, "housed": 0, "flocks": []} for pk in shed_ids}
    for r in rows:
        shed = out[r["shed_id"]]
        shed["live"] += r["live"]
        shed["housed"] += r["housed"] or 0
        shed["flocks"].append({"flock": flocks[r["flock_id"]], "live": r["live"], "housed": r["housed"] or 0})
    return out


def farms_holding(flock, day=None):
    """The farms whose sheds held the flock's birds at the end of ``day`` (or hold them now), plus, for a
    day, those that saw birds come or go on it."""
    rows = LayerBirdLedger.objects.filter(flock_id=flock.pk)
    if day:
        rows = rows.filter(date__lte=day)
    held = set(rows.values("shed_id", "shed__farm_id").order_by().annotate(birds=Sum("quantity"))
               .filter(birds__gt=0).values_list("shed__farm_id", flat=True))
    if day:
        held |= set(LayerBirdLedger.objects.filter(flock_id=flock.pk, date=day)
                    .values_list("shed__farm_id", flat=True))
    return held


def farm_ids_on(flock, day=None):
    """The farms the flock was on on ``day`` (now, if none is given): those whose sheds held its birds at
    the end of the day, or saw them come or go that day. A flock with no birds then is where it last was,
    and one never housed is on its starting farm. Read from the ledger; nothing stores it.

    A flock that has never moved is always on exactly its starting farm."""
    held = farms_holding(flock, day)
    if held:
        return held
    rows = LayerBirdLedger.objects.filter(flock_id=flock.pk)
    if day:
        rows = rows.filter(date__lte=day)
    last = rows.order_by("-date", "-id").values_list("shed__farm_id", flat=True).first()
    return {last or flock.farm_id}


def farm_label(flock):
    """The farm or farms the flock is on, by name: "Sunrise" or, while it is on two, "Sunrise + Green Valley"
    with its starting farm first."""
    ids = farm_ids_on(flock)
    if ids == {flock.farm_id}:
        return flock.farm.name
    farms = sorted(LayerFarm.objects.filter(pk__in=ids), key=lambda f: (f.pk != flock.farm_id, f.name))
    return " + ".join(f.name for f in farms)


def flocks_on_farm(flocks, farm_id):
    """``flocks`` narrowed to those on that farm now (a flock being moved is on both)."""
    return flocks_on_farms(flocks, [farm_id])


def flocks_on_farms(flocks, farm_ids):
    """``flocks`` narrowed to those on any of these farms now."""
    wanted = set(farm_ids)
    return flocks.filter(pk__in=[f.pk for f in flocks if wanted & set(farm_ids_on(f))])


def occupied_shed_ids():
    """Sheds with birds in them now."""
    return (LayerBirdLedger.objects.values("shed_id").annotate(birds=Sum("quantity")).filter(birds__gt=0)
            .values_list("shed_id", flat=True))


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
