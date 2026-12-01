"""The Layer dashboard and flock page as plain data, so the web pages and the phone show the same figures."""
from django.db.models import Sum
from django.utils import timezone
from django.utils.dateparse import parse_date

from layer import formats
from layer.forms import scoped_farms, scoped_flocks
from layer.models import (LayerBirdLedger, LayerChickReceipt, LayerDailyRecord, LayerEggCollection,
                          LayerFeedConsumption, LayerFlock, LayerPlacement, LayerProductionStandard, LayerShed,
                          WorkflowDocument)
from layer.register_totals import AWAITING_STATUSES
from layer.scoping import allowed_shed_ids, scope
from layer.services import costing, rearing
from layer.services import eggs as egg_svc
from layer.services import flock as flock_svc


def chosen_day(text):
    """The day asked for as YYYY-MM-DD. Nothing, nonsense or a day still to come means today."""
    today = timezone.localdate()
    try:
        day = parse_date(text or "")
    except ValueError:                                   # well formed but no such day, such as 30 February
        day = None
    return day if day and day < today else today


def dashboard(user, day=None):
    """The dashboard's figures for ``day`` (today unless given), within what ``user`` may see. Bird counts
    and egg stock are as they stood at the end of that day. Documents awaiting action are always those
    waiting now."""
    today = timezone.localdate()
    day = day or today
    past = day < today
    # An inactive farm stays on the dashboard while it has birds: they are never left out of the count.
    holding = {r["shed__farm_id"] for r in LayerBirdLedger.objects.filter(date__lte=day)
               .values("shed__farm_id").annotate(birds=Sum("quantity")) if r["birds"] > 0}
    farms = [f for f in scoped_farms(user) if f.is_active or f.pk in holding]
    farm_ids = [f.pk for f in farms]
    per_shed, names = {}, {}
    for r in (LayerBirdLedger.objects.filter(shed__farm_id__in=farm_ids, date__lte=day)
              .values("shed_id", "flock__name").annotate(birds=Sum("quantity")).order_by("flock__name")):
        per_shed[r["shed_id"]] = per_shed.get(r["shed_id"], 0) + r["birds"]
        if r["birds"] > 0:                               # a flock that has left the shed is not named
            names.setdefault(r["shed_id"], []).append(r["flock__name"])
    sheds = list(scope(user, LayerShed.objects.select_related("farm__branch")).filter(farm_id__in=farm_ids).select_related("farm")
                 .order_by("farm__name", "name"))
    shed_rows, farm_totals = [], {f.pk: 0 for f in farms}
    for s in sheds:
        birds = per_shed.get(s.pk, 0)
        farm_totals[s.farm_id] += birds
        shed_rows.append({"shed": s, "birds": birds, "flocks": ", ".join(names.get(s.pk, [])),
                          "util": round(birds * 100 / s.capacity, 1) if s.capacity else None})
    if past:                                             # a flock's status has no history, its birds do
        held_birds = (LayerBirdLedger.objects.filter(date__lte=day).values("flock_id")
                      .annotate(birds=Sum("quantity")).filter(birds__gt=0).values_list("flock_id", flat=True))
        active = scoped_flocks(user).filter(pk__in=list(held_birds))
    else:
        active = scoped_flocks(user).filter(status=LayerFlock.ACTIVE)
    pending = {
        "Chick receipts awaiting action": scope(user, LayerChickReceipt.objects.filter(
            status__in=AWAITING_STATUSES)).count(),
        "Placements awaiting action": scope(user, LayerPlacement.objects.filter(
            status__in=AWAITING_STATUSES)).count(),
    }
    scoped_records = scope(user, LayerDailyRecord.objects.filter(status=WorkflowDocument.POSTED, date=day))
    overdue = held = 0
    for fl in active:
        overdue += sum(1 for r in rearing.vaccinations_due(fl, day) if r["status"] == "overdue")
        held += 1 if rearing.egg_sale_blocked_until(fl, day, given_by_then=past) else 0
    on_the_way = scope(user, rearing.transit_moves().filter(date=day))
    dead_on_the_way = on_the_way.aggregate(t=Sum("dead_in_transit"))["t"] or 0
    suffix = "" if past else " today"
    rearing_cards = {
        f"Dead{suffix}": (scoped_records.aggregate(t=Sum("mortality"))["t"] or 0) + dead_on_the_way,
        f"Culled{suffix}": scoped_records.aggregate(t=Sum("culls"))["t"] or 0,
        f"Feed{suffix} (kg)": scope(user, LayerFeedConsumption.objects.filter(
            status=WorkflowDocument.POSTED, date=day)).aggregate(t=Sum("quantity_kg"))["t"] or 0,
        "Vaccinations overdue": overdue, "Flocks on egg withdrawal": held}
    egg_day = egg_svc.egg_counts(scope(user, LayerEggCollection.objects.filter(
        status=WorkflowDocument.POSTED, date=day)))
    laying_cards = {("Eggs collected" if past else "Eggs today"): egg_day["total"],
                    "For grading": egg_day["gradeable"], f"Wasted{suffix}": egg_day["wastage"]}
    # Every egg store of the user's farms, inactive ones included: eggs held there are still stock.
    stock = egg_svc.stock_by_grade(farms=[f for f in scoped_farms(user) if f.egg_store_id],
                                   as_of=day if past else None)
    laying_cards["Graded eggs in stock"] = formats.plain_count(
        sum(v for k, v in stock["totals"].items() if k != "Ungraded"))
    return {
        "day": day, "today": today, "past": past,
        "rearing_cards": rearing_cards, "laying_cards": laying_cards, "flocks": active,
        "active_flocks": active.count(), "live_birds": sum(farm_totals.values()),
        "farm_rows": [{"farm": f, "birds": farm_totals[f.pk],
                       "sheds": sum(1 for s in sheds if s.farm_id == f.pk)} for f in farms],
        "shed_rows": shed_rows, "pending": pending, "dead_on_the_way": dead_on_the_way}


#: A flock's life, in order. Brooding, Growing and Laying are by age, as ``rearing.stage`` says.
STAGES = ("Planned", "Brooding", "Growing", "Laying", "Closed")


def stage_line(user, flock, summary):
    """``{"steps": [(name, "done" | "now" | "to come")], "next": what to do now or None}``. ``summary`` is the
    flock's rearing figures, or ``None`` before it has an age."""
    from django.urls import reverse

    from user.access import user_can

    if flock.status == LayerFlock.CLOSED:
        current = "Closed"
    elif flock.status == LayerFlock.PLANNED:
        current = "Planned"
    else:
        current = rearing.stage(flock)
    at = STAGES.index(current) if current in STAGES else None
    steps = [(name, "now" if i == at else "done" if at is not None and i < at else "to come")
             for i, name in enumerate(STAGES)]

    def step(text, tab="", url_name="", problem=False):
        url = reverse(url_name) if url_name and user_can(user, tab, "add") else ""
        return {"text": text, "url": url, "problem": problem}

    todo = None
    if current == "Planned":
        posted = list(flock.receipts.filter(status=WorkflowDocument.POSTED))
        if flock.is_opening_balance:
            todo = step("Next: place the opening birds", "layer_placement_list", "layer_placement_add")
        elif not posted:
            todo = step("Next: record the chick receipt", "layer_chick_receipt_list", "layer_chick_receipt_add")
        elif sum(r.unplaced_birds() for r in posted) > 0:
            todo = step("Next: place the birds", "layer_placement_list", "layer_placement_add")
    elif current == "Closed":
        closure = flock.closures.filter(status=WorkflowDocument.POSTED).first()
        if closure is not None:
            todo = step(f"Closed on {closure.date:%d-%b-%Y} ({closure.get_reason_display().lower()})")
    elif summary is not None:
        due = summary["vaccinations"]
        if due:
            first = due[0]
            todo = step(f"Next vaccination: {first['schedule'].name}, due {first['due_date']:%d-%b-%Y} "
                        f"({first['status']})", problem=first["status"] == "overdue")
        else:
            todo = step("No vaccination due in the coming week")
    return {"steps": steps, "next": todo}


def flock_overview(user, flock):
    """Everything the flock page shows. The flock's own totals are whole; shed by shed, a user held to
    some sheds gets those only."""
    standard = (LayerProductionStandard.objects
                .filter(breed=flock.breed, status=LayerProductionStandard.ACTIVE).first())
    ledger = flock.ledger.select_related("shed").order_by("-date", "-id")
    placements = flock.placements.select_related("shed")
    allocations = flock_svc.flock_allocations(flock)
    my_sheds = allowed_shed_ids(user)
    if my_sheds is not None:                 # shed by shed, only theirs; the flock's own totals stay whole
        ledger = ledger.filter(shed_id__in=my_sheds)
        placements = placements.filter(shed_id__in=my_sheds)
        allocations = [a for a in allocations if a["shed"].pk in my_sheds]
    ledger = ledger[:25]
    figures = rearing.summary(flock) if flock.age_days() is not None else None
    return {
        "stage_line": stage_line(user, flock, figures),
        "flock": flock, "live": flock.live_birds(), "housed": flock.birds_housed(),
        # said only where it holds something back: some of this flock's sheds are not theirs
        "allocations": allocations,
        "shed_limited": my_sheds is not None and flock.ledger.exclude(shed_id__in=my_sheds).exists(),
        "receipts": flock.receipts.all(), "placements": placements,
        "ledger": ledger, "standard": standard, "age_days": flock.age_days(),
        "age_weeks": flock.age_weeks(), "rearing": figures,
        "laying": egg_svc.summary(flock), "costing": costing.summary(flock)}
