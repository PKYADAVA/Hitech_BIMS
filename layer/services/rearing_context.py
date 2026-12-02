"""What the Weight Monitoring, Flock Closure, Bird Transfer and Vaccination and Medicine forms show while an entry
is typed. Read-only: nothing here saves, and every rule quoted is the one the report or the posting already
applies.

- A weighing: the standard weight for the age and how far the sample is from it, flagged by the same tolerance
  as the Weight vs Standard report.
- A closure: what stands between the flock and closing it (birds still on the books, bird movements after the
  date), and the entries not yet posted, which closing would leave unable to be posted.
- A transfer: the shed the birds leave beside the shed they join, before and after, with the two refusals
  posting would make (not enough birds, not enough room).
- A vaccination or medicine: birds in the shed, what the store can issue, and until when eggs will be held.
- A chick receipt: the live birds after the dead on arrival, the amount and what each live bird cost, what has
  been placed and what is left.
- A placement: the receipt the birds come from beside the shed they go into, with the refusals posting makes
  (more than the receipt has left, more than the shed has room for, a closed flock).
"""
from datetime import timedelta
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import Max, Q, Sum
from django.urls import reverse

from layer import formats
from layer.models import (LayerBirdLedger, LayerBirdTransfer, LayerChickReceipt, LayerFlock, LayerFlockExpense,
                          LayerPlacement, LayerWeightRecord, WorkflowDocument)
from layer.scoping import allowed_shed_ids, scope
from layer.services import stock
from layer.services.rearing import egg_sale_blocked_until, mortality_totals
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


def _rows_without(record, model=LayerBirdTransfer):
    """The bird ledger without what this entry itself wrote: a posted one being corrected is reversed before
    it is posted again."""
    rows = LayerBirdLedger.objects.all()
    if record.pk:
        rows = rows.exclude(source_content_type=ContentType.objects.get_for_model(model),
                            source_object_id=record.pk)
    return rows


def _sum(rows):
    return rows.aggregate(t=Sum("quantity"))["t"] or 0


def of_transfer_form(user, form):
    """``None`` until the date, flock and the shed the birds leave are all sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "from_shed")):
        return None
    record = form.instance
    day, flock, source = data["date"], data["flock"], data["from_shed"]
    target, into = data.get("to_shed"), data.get("to_flock")
    quantity, died = data.get("quantity") or 0, data.get("dead_in_transit") or 0
    arriving = max(quantity - died, 0)
    mixing = bool(into and into.pk != flock.pk)
    rows = _rows_without(record)
    mine = rows.filter(flock=flock, shed=source)
    # as posting counts them: no more than the shed held that day, nor than it holds now
    held = min(_sum(mine.filter(date__lte=day)), _sum(mine))
    short = quantity > held
    leaving = {"title": f"From {source.name}, {source.farm.name}", "items": [
        [f"{flock.name} birds there", formats.whole(held), False],
        ["Left after the move", "not enough birds" if short else formats.whole(held - quantity), short]]}
    notes = []
    if short:
        notes.append(_note(f"{source.name} holds {formats.whole(held)} birds of flock {flock.name} for this date; "
                           f"{formats.whole(quantity)} cannot be moved.", problem=True))
    groups = [leaving]
    if target is not None:
        now = _sum(rows.filter(shed=target))
        if target.pk == source.pk:
            now -= quantity                                   # mixed where they stand: they take no new room
        capacity = target.capacity
        full = bool(capacity and now + arriving > capacity)
        items = [["Birds there, all flocks", formats.whole(_sum(rows.filter(shed=target))), False],
                 ["After the move", formats.whole(now + arriving), full],
                 ["Capacity", formats.whole(capacity) if capacity else "no limit", False]]
        if capacity:
            items.append(["Room left", "none" if full else formats.whole(capacity - now - arriving), full])
        if died:
            items.append(["Arriving", f"{formats.whole(arriving)} ({formats.whole(died)} died on the way)", False])
        joins = into if mixing else flock
        groups.append({"title": f"To {target.name}, {target.farm.name}" + (f" into {joins.name}" if mixing else ""),
                       "items": items})
        if full:
            notes.append(_note(f"{target.name} holds {formats.whole(now)} of {formats.whole(capacity)} birds; "
                               f"{formats.whole(arriving)} more would exceed its capacity.", problem=True))
    if mixing:
        record.date, record.flock, record.to_flock = day, flock, into
        notes.append(_note("You are mixing two flocks. " + " ".join(record.mixing_warnings())))
    return {"title": f"{flock.name}: where the birds move", "items": [], "groups": groups, "notes": notes}


def _stock_unit(item):
    """The unit the item's stock is held in, ready to follow a figure; nothing where none is set."""
    uom = item.storage_uom or item.consumption_uom
    return f" {uom.symbol or uom.name}" if uom else ""


def of_health_form(user, form):
    """``None`` until the date, flock and shed are all sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    record = form.instance
    day, flock, shed = data["date"], data["flock"], data["shed"]
    treated, quantity, item = data.get("birds_treated"), data.get("quantity"), data.get("item")
    withdrawal = data.get("withdrawal_days") or 0
    birds = _sum(LayerBirdLedger.objects.filter(flock=flock, shed=shed, date__lte=day))      # as posting counts
    _weeks, age = _age_item(flock, day)
    items = [age, ["Birds in shed", formats.whole(birds), False]]
    notes = []
    if treated and treated > birds:
        items[-1][2] = True
        notes.append(_note(f"{shed.name} holds only {formats.whole(birds)} birds of flock {flock.name} on this date, "
                           f"so {formats.whole(treated)} treated cannot be posted.", problem=True))

    until = day + timedelta(days=withdrawal) if withdrawal else None
    standing = egg_sale_blocked_until(flock, day, given_by_then=True, besides=record.pk)
    items.append(["Eggs held by this entry",
                  f"until {until:%d-%b-%Y}" if until else "not held (no withdrawal days)", False])
    if standing is not None:
        items.append(["Already held by earlier medicine", f"until {standing:%d-%b-%Y}", False])
    if until:
        last = max(until, standing) if standing else until
        notes.append(_note(f"This flock's eggs must not be sold until {last:%d-%b-%Y} has passed."))

    if item is not None:
        store = shed.farm.feed_store
        if store is None:
            notes.append(_note(f"{shed.farm.name} has no feed store, so this entry cannot be posted.", problem=True))
        else:
            held = stock.available_to(record, item.pk, store.pk, day)
            short = bool(quantity and quantity > held)
            unit = _stock_unit(item)
            items.append(["In store", f"{formats.number(held)}{unit} at {store.name}", short])
            if short:
                notes.append(_note(f"Only {formats.number(held)}{unit} can be issued from {store.name} for this "
                                   f"date, so {formats.number(quantity)}{unit} cannot be posted.", problem=True))
    return {"title": f"{flock.name} in {shed.name}, {shed.farm.name}", "items": items, "notes": notes}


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


def _typed_whole(form, name):
    """A whole number as typed, even where the form refused it: its own check may have dropped it."""
    value = form.cleaned_data.get(name)
    if value is None:
        raw = str(form.data.get(form.add_prefix(name)) or "").strip().replace(",", "")
        value = int(raw) if raw.isdigit() else None
    return value


def _typed_date(form, name):
    """A date as typed, even where the form refused it."""
    value = form.cleaned_data.get(name)
    if value is None:
        try:
            value = form.fields[name].to_python(form.data.get(form.add_prefix(name)))
        except ValidationError:
            value = None
    return value


def _committed(receipt, besides):
    """Birds of the receipt already placed or on their way to being placed, as the placement form counts them."""
    rows = receipt.placements.exclude(status__in=[WorkflowDocument.DRAFT, WorkflowDocument.CANCELLED])
    return sum(rows.exclude(pk=besides).values_list("quantity", flat=True))


def of_receipt_form(user, form):
    """``None`` until the date and flock are sound."""
    from user.access import user_can

    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock")):
        return None
    record = form.instance
    day, flock = data["date"], data["flock"]
    bought, free, dead = (_typed_whole(form, n) or 0 for n in ("qty_received", "free_qty", "initial_mortality"))
    rate, hatched = data.get("rate"), _typed_date(form, "hatch_date")
    live = bought + free - dead
    items = [["Chargeable birds", formats.whole(bought), False], ["Free birds", formats.whole(free), False],
             ["Dead on arrival", formats.whole(dead), dead > bought + free],
             ["Live birds", formats.whole(max(live, 0)), live <= 0 and bool(bought)]]
    notes = []
    if dead > bought + free:
        notes.append(_note("Dead on arrival cannot be more than the birds received.", problem=True))
    elif bought and live <= 0:
        notes.append(_note("A receipt with no live birds cannot be posted.", problem=True))
    if bought + free and dead and dead <= bought + free:
        lost = (Decimal(dead * 100) / (bought + free)).quantize(Decimal("0.01"))
        items.append(["Lost on arrival", f"{formats.number(lost)}%", False])
    if rate is not None and bought:
        amount = (Decimal(bought) * rate).quantize(Decimal("0.01"))
        items.append(["Amount (chargeable birds x rate)", formats.money(amount), False])
        if live > 0:
            items.append(["Cost per live bird", formats.money(amount / live), False])
    if hatched:
        if hatched > day:
            items.append(["Age on arrival", "hatch date is after the receipt", True])
            notes.append(_note("The hatch date cannot be after the receipt date.", problem=True))
        else:
            days = (day - hatched).days
            items.append(["Age on arrival", f"{days} day{'' if days == 1 else 's'}", False])
    if record.pk:                                    # a saved receipt: what has already been done with its birds
        placed = _committed(record, besides=0)
        if placed:
            items.append(["Already placed", formats.whole(placed), live < placed])
            if live < placed:
                notes.append(_note(f"{formats.whole(placed)} of these birds are already placed, more than the "
                                   f"{formats.whole(max(live, 0))} live birds now typed."))
            else:
                items.append(["Left to place", formats.whole(live - placed), False])
    if user_can(user, "layer_chick_receipt_list", "view"):
        earlier = scope(user, LayerChickReceipt.objects.filter(flock=flock, status=WorkflowDocument.POSTED)
                        .exclude(pk=record.pk))
        count = earlier.count()
        if count:
            birds = sum(r.net_birds for r in earlier)
            items.append(["Earlier receipts for this flock", f"{count} ({formats.whole(birds)} live birds)", False])
    return {"title": f"{flock.name} ({flock.breed.name}), {flock.farm.name}", "items": items, "notes": notes}


def of_placement_form(user, form):
    """``None`` until the date, flock and shed are sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    record = form.instance
    day, flock, shed, receipt = data["date"], data["flock"], data["shed"], data.get("receipt")
    opening = data.get("kind") == LayerPlacement.OPENING
    quantity = _typed_whole(form, "quantity") or 0
    notes, groups = [], []
    _weeks, age = _age_item(flock, day)

    if receipt is not None and not opening:
        committed = _committed(receipt, besides=record.pk or 0)
        left = receipt.net_birds - committed
        over = quantity > left
        groups.append({"title": f"From receipt {receipt.receipt_no}", "items": [
            ["Live birds on the receipt", formats.whole(receipt.net_birds), False],
            ["Placed or waiting", formats.whole(committed), False],
            ["Left to place", formats.whole(left), over],
            ["Left after this placement", "not enough birds" if over else formats.whole(left - quantity), over]]})
        if over:
            notes.append(_note(f"Only {formats.whole(left)} birds of {receipt.receipt_no} are left to place; "
                               f"{formats.whole(quantity)} cannot be placed.", problem=True))
        if receipt.status != WorkflowDocument.POSTED:
            notes.append(_note(f"{receipt.receipt_no} must be posted before its birds are placed.", problem=True))

    rows = _rows_without(record, LayerPlacement)
    now = _sum(rows.filter(shed=shed))
    capacity = shed.capacity
    full = bool(capacity and now + quantity > capacity)
    mine = _sum(rows.filter(shed=shed, flock=flock))
    items = [["Birds there now, all flocks", formats.whole(now), False],
             ["After this placement", formats.whole(now + quantity), full],
             ["Capacity", formats.whole(capacity) if capacity else "no limit", False]]
    if capacity:
        items.append(["Room left", "none" if full else formats.whole(capacity - now - quantity), full])
    if mine and mine != now:
        items.append([f"Of which flock {flock.name}", formats.whole(mine), False])
    groups.append({"title": f"Into {shed.name}, {shed.farm.name}", "items": items})
    if full:
        notes.append(_note(f"{shed.name} holds {formats.whole(now)} of {formats.whole(capacity)} birds; "
                           f"{formats.whole(quantity)} more would exceed its capacity.", problem=True))
    if flock.status == LayerFlock.CLOSED:
        notes.append(_note("This flock is closed. Cancel its flock closure first if this entry still has to be "
                           "made or changed.", problem=True))
    head = [age, ["Birds housed so far", formats.whole(_sum(rows.filter(flock=flock))), False]]
    return {"title": f"{flock.name}: placing birds" + (" (opening balance)" if opening else ""),
            "items": head, "groups": groups, "notes": notes}
