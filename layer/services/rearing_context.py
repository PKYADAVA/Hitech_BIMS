"""What the Weight Monitoring and Flock Closure forms show while an entry is typed. Read-only: nothing here
saves, and every rule quoted is the one the report or the posting already applies.

- A weighing: the standard weight for the age and how far the sample is from it, flagged by the same tolerance
  as the Weight vs Standard report.
- A closure: what stands between the flock and closing it (birds still on the books, bird movements after the
  date), and the entries not yet posted, which closing would leave unable to be posted.
"""
from django.db.models import Max, Q, Sum
from django.urls import reverse

from layer import formats
from layer.models import LayerBirdLedger, LayerFlockExpense, LayerWeightRecord, WorkflowDocument
from layer.scoping import allowed_shed_ids, scope
from layer.services.rearing import mortality_totals
from layer.services.standards import line_for, standard_for, variance_pct

WEIGHT_TAB = "layer_weight_record_list"


def _age_item(flock, day):
    weeks = flock.age_weeks(day)
    return weeks, ["Age", "not known" if weeks is None else f"{weeks} week{'' if weeks == 1 else 's'}", False]


def _note(text, url="", problem=False):
    return {"text": text, "url": url, "problem": problem}


def of_weight_form(user, form):
    """``None`` until the date, flock and shed are all sound."""
    from user.access import user_can

    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    day, flock, shed = data["date"], data["flock"], data["shed"]
    record, typed, sample = form.instance, data.get("avg_weight_g"), data.get("sample_size")
    birds = (LayerBirdLedger.objects.filter(flock=flock, shed=shed, date__lte=day)
             .aggregate(t=Sum("quantity"))["t"] or 0)
    weeks, age = _age_item(flock, day)
    standard = standard_for(flock.breed, day)
    line = line_for(standard, weeks)
    target = line.body_weight_g if line else None

    items = [age, ["Birds in shed", formats.whole(birds), False],
             ["Standard weight", f"{formats.number(target)} g" if target is not None else "not set", False]]
    notes = []
    difference = variance_pct(typed, target)
    if difference is not None:
        below = bool(standard and difference < -standard.weight_tolerance_pct)       # the report's own flag
        items.append(["Against standard", f"{difference:+}%", below])
        if below:
            notes.append(_note(f"Below tolerance: more than {formats.number(standard.weight_tolerance_pct)}% "
                               "under the standard weight for this age.", problem=True))
    if standard is not None:
        items.append(["Uniformity needed to move", f"{formats.number(standard.min_uniformity_pct)}%", False])
    if user_can(user, WEIGHT_TAB, "view"):
        earlier = scope(user, LayerWeightRecord.objects.filter(
            flock=flock, shed=shed, status=WorkflowDocument.POSTED, date__lt=day)
            .exclude(pk=record.pk)).order_by("-date", "-id").first()
        if earlier is not None:
            shown = f"{formats.number(earlier.avg_weight_g)} g on {earlier.date:%d-%b-%Y}"
            if typed is not None:
                shown += f" ({formats.signed(typed - earlier.avg_weight_g)} g since)"
            items.append(["Last weighing", shown, False])
        same = scope(user, LayerWeightRecord.objects.filter(flock=flock, shed=shed, date=day)
                     .exclude(status=WorkflowDocument.CANCELLED).exclude(pk=record.pk)).first()
        if same is not None:
            notes.append(_note(f"{same} already covers this flock, shed and day ({same.get_status_display()}). "
                               "Open it instead of adding another.",
                               reverse("layer_weight_record_detail", args=[same.pk]), True))
    if sample and sample > birds:
        notes.append(_note(f"The sample of {formats.whole(sample)} is more than the {formats.whole(birds)} "
                           "birds in this shed."))
    return {"title": f"{flock.name} in {shed.name}, {shed.farm.name}", "items": items, "notes": notes}


def _unposted(user, flock, docs):
    """``(notes, total, blocked)``: the flock's entries still to be posted. ``blocked`` counts those that could
    not be posted once the flock is closed. Only what the user may open is listed; the rest is counted."""
    from user.access import user_can

    notes, total, blocked, hidden = [], 0, 0, 0
    for key, cfg in docs.items():
        model = cfg["model"]
        names = {field.name for field in model._meta.get_fields()}
        if key == "flock_closure" or "flock" not in names:
            continue
        mine = Q(flock=flock) | Q(to_flock=flock) if "to_flock" in names else Q(flock=flock)
        waiting = model.objects.filter(mine).exclude(
            status__in=[WorkflowDocument.POSTED, WorkflowDocument.CANCELLED])
        count = waiting.count()
        if not count:
            continue
        total += count
        if model is not LayerFlockExpense:                    # an expense can still be posted afterwards
            blocked += count
        seen = scope(user, waiting).count() if user_can(user, cfg["tab"], "view") else 0
        hidden += count - seen
        if seen:
            query = f"?flock={flock.pk}" if cfg.get("has_flock", True) else ""
            notes.append(_note(f"{cfg['title']}: {seen} not posted", reverse(f"layer_{key}_list") + query))
    if hidden:
        notes.append(_note(f"{hidden} more not posted, on screens or farms outside your access."))
    return notes, total, blocked


def of_closure_form(user, form, docs):
    """``docs``: the record types (``layer.views.DOCS``). ``None`` until the date and flock are sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock")):
        return None
    day, flock = data["date"], data["flock"]
    live = flock.live_birds()                                          # what posting looks at
    later = flock.ledger.filter(date__gt=day).aggregate(last=Max("date"))["last"]
    _weeks, age = _age_item(flock, day)
    totals = mortality_totals(flock, day)
    waiting_notes, waiting, blocked = _unposted(user, flock, docs)

    ready = not live and later is None
    items = [age, ["Birds housed", formats.whole(totals["housed"]), False],
             ["Dead", formats.whole(totals["mortality"]), False],
             ["Culled", formats.whole(totals["culls"]), False],
             ["Birds still on the books", formats.whole(live), bool(live)],
             ["Entries not posted", formats.whole(waiting), False],
             ["Can it be closed?", "yes" if ready else "not yet", not ready]]
    notes = []
    if live:
        notes.append(_note(f"{formats.whole(live)} birds are still on the books, so the closure cannot be posted. "
                           "Sell or cull them first.", problem=True))
        mine = allowed_shed_ids(user)
        held = [r for r in (flock.ledger.values("shed_id", "shed__name", "shed__farm__name")
                            .order_by("shed__farm__name", "shed__name").annotate(birds=Sum("quantity")))
                if r["birds"]]
        for r in held:
            if mine is None or r["shed_id"] in mine:
                notes.append(_note(f"{r['shed__farm__name']} / {r['shed__name']}: {formats.whole(r['birds'])} birds"))
        elsewhere = sum(r["birds"] for r in held if mine is not None and r["shed_id"] not in mine)
        if elsewhere:
            notes.append(_note(f"{formats.whole(elsewhere)} birds are in sheds outside your access."))
    if later is not None:
        notes.append(_note(f"Birds moved after {day:%d-%b-%Y} (latest on {later:%d-%b-%Y}), so the closure cannot "
                           "be posted with this date.", problem=True))
    if blocked:
        notes.append(_note(f"{formats.whole(blocked)} of the entries not posted cannot be posted once the flock is "
                           "closed. Post or delete them first. Flock expenses can still be posted afterwards."))
    return {"title": f"{flock.name} ({flock.breed.name})", "items": items, "notes": notes + waiting_notes}
