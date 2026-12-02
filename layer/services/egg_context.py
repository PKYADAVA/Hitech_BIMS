"""What the Egg Collection, Egg Inspection and Egg Packing forms show while an entry is typed. Read-only:
nothing here saves, and every refusal quoted is the one posting makes.

- A collection: the day's eggs by what becomes of them (for grading, wasted), the birds that could have laid,
  and what posting would refuse (more eggs in a day than birds, no egg store, no ungraded egg item).
- An inspection: the defect percentage and whether it passes the limit in the stock settings.
- A packing: the eggs in the packs, what the store holds loose and what is left after.
"""
from decimal import Decimal

from django.db.models import Sum
from django.urls import reverse

from inventory.models import warehouse_item_stock
from layer import formats
from layer.models import (LayerEggCollection, LayerEggPacking, LayerStockSettings, WorkflowDocument)
from layer.scoping import scope
from layer.services import stock
from layer.services.rearing_context import _age_item, _note, _stock_unit, _typed_whole

COLLECTION_TAB = "layer_egg_collection_list"


def _pct(part, whole):
    """``12.34%``, or nothing when there is no whole to take it of."""
    if not whole:
        return None
    return f"{formats.number((Decimal(part) * 100 / Decimal(whole)).quantize(Decimal('0.01')))}%"


def of_collection_form(user, form):
    """``None`` until the date, flock and shed are sound."""
    from user.access import user_can

    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    record = form.instance
    day, flock, shed = data["date"], data["flock"], data["shed"]
    typed = {name: _typed_whole(form, name) or 0 for name in LayerEggCollection.GRADEABLE + LayerEggCollection.WASTAGE}
    grading = sum(typed[n] for n in LayerEggCollection.GRADEABLE)
    wasted = sum(typed[n] for n in LayerEggCollection.WASTAGE)
    total = grading + wasted
    birds = record.birds_laying()                                      # as posting counts them
    elsewhere = LayerEggCollection.objects.filter(
        flock=flock, shed=shed, date=day, status=WorkflowDocument.POSTED).exclude(pk=record.pk)
    others = sum(c.total for c in elsewhere)
    laid_today = others + total

    _weeks, age = _age_item(flock, day)
    items = [age, ["Birds that could lay", formats.whole(birds), False],
             ["For grading", formats.whole(grading), False], ["Wasted", formats.whole(wasted), False],
             ["Eggs this round", formats.whole(total), False]]
    shown = _pct(wasted, total)
    if shown is not None:
        items.append(["Wasted share", shown, False])
    if others:
        items.append(["Other rounds today", formats.whole(others), False])
        items.append(["Day's total", formats.whole(laid_today), laid_today > birds])
    over = laid_today > birds
    if birds and total:
        per_hundred = (Decimal(laid_today * 100) / birds).quantize(Decimal("0.1"))
        items.append(["Eggs per 100 birds, the day", formats.number(per_hundred), over])
    notes = []
    if over:
        notes.append(_note(f"{formats.whole(laid_today)} eggs on {day:%d-%b-%Y} would be more than the "
                           f"{formats.whole(birds)} birds in {shed.name}; a hen lays at most one egg a day, so "
                           "this cannot be posted.", problem=True))
    if grading:
        cfg = LayerStockSettings.get_solo()
        if cfg.ungraded_egg_item is None:
            notes.append(_note("No ungraded egg item is set, so the eggs cannot be stocked. Choose one under Layer "
                               "> Access & Workflow Settings.", problem=True))
        elif shed.farm.egg_store is None:
            notes.append(_note(f"Farm {shed.farm.name} has no egg store set, so the eggs cannot be stocked. Set it "
                               "on the Layer Farm master.", problem=True))
        elif cfg.egg_account is None:
            notes.append(_note("No account is set for egg documents, so the eggs cannot be stocked. Choose one "
                               "under Layer > Access & Workflow Settings.", problem=True))
    if user_can(user, COLLECTION_TAB, "view") and data.get("round"):
        same = scope(user, LayerEggCollection.objects.filter(flock=flock, shed=shed, date=day, round=data["round"])
                     .exclude(status=WorkflowDocument.CANCELLED).exclude(pk=record.pk)).first()
        if same is not None:
            notes.append(_note(f"{same} already covers this flock, shed, day and round "
                               f"({same.get_status_display()}). Open it instead of adding another.",
                               reverse("layer_egg_collection_detail", args=[same.pk]), True))
    return {"title": f"{flock.name} in {shed.name}, {shed.farm.name}", "items": items, "notes": notes}


def of_inspection_form(user, form):
    """``None`` until the date, flock and shed are sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "flock", "shed")):
        return None
    day, flock, shed = data["date"], data["flock"], data["shed"]
    sample = _typed_whole(form, "sample_size") or 0
    counts = {n: _typed_whole(form, n) or 0 for n in ("cracked", "dirty", "blood_spots", "weak_shell")}
    defects = sum(counts.values())
    _weeks, age = _age_item(flock, day)
    items = [age, ["Eggs inspected", formats.whole(sample), False], ["Defective eggs", formats.whole(defects), False]]
    notes = []
    if sample:
        pct = (Decimal(defects) * 100 / sample).quantize(Decimal("0.01"))      # as the saved inspection works it out
        limit = LayerStockSettings.get_solo().max_defect_pct
        fails = pct > limit
        items += [["Defect rate", f"{formats.number(pct)}%", fails], ["Limit", f"{formats.number(limit)}%", False],
                  ["Result", f"fails: above the {formats.number(limit)}% limit" if fails else "passes", fails]]
        for name, count in counts.items():
            if count > sample:
                notes.append(_note(f"{name.replace('_', ' ').capitalize()} cannot be more than the eggs "
                                   "inspected.", problem=True))
    return {"title": f"{flock.name} in {shed.name}, {shed.farm.name}", "items": items, "notes": notes}


def of_packing_form(user, form):
    """``None`` until the date, farm, grade and pack unit are sound."""
    data = form.cleaned_data
    if not all(data.get(name) for name in ("date", "farm", "grade", "pack_unit")):
        return None
    record = form.instance
    day, farm, grade, unit = data["date"], data["farm"], data["grade"], data["pack_unit"]
    packs = _typed_whole(form, "packs") or 0
    eggs = packs * unit.eggs_per_unit
    items = [["Eggs in these packs", f"{formats.whole(packs)} x {formats.whole(unit.eggs_per_unit)} = "
                                     f"{formats.whole(eggs)}", False]]
    notes = []
    store = farm.egg_store
    if store is None:
        notes.append(_note(f"Farm {farm.name} has no egg store set, so this cannot be posted.", problem=True))
    else:
        held = min(warehouse_item_stock(grade.item_id, store.pk, as_of_date=day),
                   warehouse_item_stock(grade.item_id, store.pk))                       # as posting counts it
        packed = (LayerEggPacking.objects.filter(farm=farm, grade=grade, status=WorkflowDocument.POSTED)
                  .exclude(pk=record.pk).aggregate(t=Sum("eggs"))["t"] or 0)
        loose = held - packed
        short = eggs > loose
        items += [[f"Grade {grade.code} in stock", formats.eggs(held), False],
                  ["Already packed", formats.whole(packed), False],
                  ["Loose, to pack", formats.eggs(loose), short],
                  ["Loose after this packing", "not enough eggs" if short else formats.eggs(loose - eggs), short]]
        if short:
            notes.append(_note(f"Only {formats.eggs(loose)} eggs of grade {grade.code} are held loose at {store.name} "
                               f"({formats.eggs(held)} in stock, {formats.whole(packed)} already packed); "
                               f"{formats.whole(eggs)} cannot be packed.", problem=True))
    material, quantity = data.get("material_item"), data.get("material_qty")
    if material is not None and store is not None:
        have = stock.available_to(record, material.pk, store.pk, day)
        short = bool(quantity and quantity > have)
        unit_name = _stock_unit(material)
        items.append(["Packing material in store", f"{formats.number(have)}{unit_name} at {store.name}", short])
        if short:
            notes.append(_note(f"Only {formats.number(have)}{unit_name} can be issued from {store.name} for this "
                               f"date, so {formats.number(quantity)}{unit_name} cannot be posted.", problem=True))
    return {"title": f"Grade {grade.code} eggs at {farm.name}", "items": items, "notes": notes}
