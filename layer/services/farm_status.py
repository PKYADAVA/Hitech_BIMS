"""What an inactive farm may still be used for.

Switching a farm off stops anything new going to it: chicks, placements, birds or eggs moved in, new flocks,
sheds and equipment. What is already there can still be looked after, sold and moved out - while the farm has
birds for the work with birds, and while it has birds or eggs for the work with eggs. Money can always be
received. A posted entry can always be corrected: only a new entry, or a correction that moves one to a
different farm or shed, is checked.

Every document is checked here when it is saved, submitted, posted or corrected (``WorkflowDocument.full_clean``),
so the website, the multi-entry table and the phone cannot differ. The dropdowns use ``usable_farm_ids``.
"""
from django.core.exceptions import ValidationError
from django.db.models import Sum

from layer.models import (LayerBirdLedger, LayerEggCollection, LayerEggGrade, LayerEggTransfer, LayerFarm,
                          LayerStockSettings, WorkflowDocument)

#: What the farm must still have for an entry to be made while it is inactive. NEW: nothing will do.
NEW, BIRDS, EGGS = "new", "birds", "eggs"

#: model -> ((field naming the farm or shed, what is needed), ...). Chick receipts and bird transfers are worked
#: out in ``_places``. A document not named here (sale returns, customer receipts, flock expenses and closures)
#: is always allowed.
RULES = {
    "layerplacement": (("shed", NEW),),
    "layerdailyrecord": (("shed", BIRDS),),
    "layerfeedconsumption": (("shed", BIRDS),),
    "layerweightrecord": (("shed", BIRDS),),
    "layerhealthevent": (("shed", BIRDS),),
    "layereggcollection": (("shed", BIRDS),),
    "layerbirdsale": (("shed", BIRDS),),
    "layeregginspection": (("shed", EGGS),),
    "layeregggrading": (("farm", EGGS),),
    "layereggpacking": (("farm", EGGS),),
    "layereggsale": (("farm", EGGS),),
    "layersalesorder": (("farm", EGGS),),
    "layereggdispatch": (("farm", EGGS),),
    "layerstockverification": (("farm", EGGS),),
    "layereggtransfer": (("from_farm", EGGS), ("to_farm", NEW)),
}

MESSAGES = {
    NEW: "{farm} is inactive, so nothing new can be sent there. Switch it on under Layer Farm to use it again.",
    BIRDS: "{farm} is inactive and has no birds left, so nothing new can be entered for its sheds.",
    EGGS: "{farm} is inactive and has no birds or eggs left, so nothing new can be entered for it.",
}


def birds_on(farm_id):
    return LayerBirdLedger.objects.filter(shed__farm_id=farm_id).aggregate(n=Sum("quantity"))["n"] or 0


def _egg_item_ids():
    ids = set(LayerEggGrade.objects.filter(item__isnull=False).values_list("item_id", flat=True))
    ungraded = LayerStockSettings.get_solo().ungraded_egg_item_id
    return ids | ({ungraded} if ungraded else set())


def has_eggs(farm):
    """Whether the farm still has eggs to deal with. Stock belongs to a store, not a farm: eggs in a store the
    farm shares count as its own only if it has ever collected eggs or had them sent to it."""
    from inventory.models import warehouse_item_stock

    if not farm.egg_store_id:
        return False
    if LayerFarm.objects.filter(egg_store_id=farm.egg_store_id).exclude(pk=farm.pk).exists() and not (
            LayerEggCollection.objects.filter(shed__farm=farm, status=WorkflowDocument.POSTED).exists()
            or LayerEggTransfer.objects.filter(to_farm=farm, status=WorkflowDocument.POSTED).exists()):
        return False
    return any(warehouse_item_stock(item, farm.egg_store_id) > 0 for item in _egg_item_ids())


def usable(farm, need):
    """Whether a new entry needing ``need`` may be made on ``farm``."""
    if farm.is_active:
        return True
    if need == NEW:
        return False
    return birds_on(farm.pk) > 0 or (need == EGGS and has_eggs(farm))


def usable_farm_ids(need):
    """The farms a new entry needing ``need`` may name: every active one, and the inactive ones that still qualify."""
    ids = set(LayerFarm.objects.filter(is_active=True).values_list("pk", flat=True))
    if need != NEW:
        ids |= {f.pk for f in LayerFarm.objects.filter(is_active=False) if usable(f, need)}
    return ids


def posted_before(doc):
    """The stored copy of a posted document, which makes whatever is being checked a correction of it."""
    if not doc.pk:
        return None
    return type(doc).objects.filter(pk=doc.pk, status=WorkflowDocument.POSTED).first()


def unchanged(doc, field):
    """Whether this is a correction that leaves ``field`` as it was posted."""
    stored = posted_before(doc)
    return stored is not None and getattr(stored, f"{field}_id") == getattr(doc, f"{field}_id")


def _places(doc):
    """(field, farm, need) for each farm the document puts something on or takes it from."""
    name = doc._meta.model_name
    if name == "layerchickreceipt":
        if doc.flock_id:
            from layer.services.flock import farms_holding
            farms = list(LayerFarm.objects.filter(pk__in=farms_holding(doc.flock) or {doc.flock.farm_id}))
            if farms and not any(f.is_active for f in farms):
                yield "flock", farms[0], NEW
        return
    if name == "layerbirdtransfer":
        if doc.to_shed_id:
            target = doc.to_shed.farm
            moving_in = bool(doc.from_shed_id) and doc.from_shed.farm_id != target.pk
            yield "to_shed", target, NEW if moving_in else BIRDS
        return
    if name == "layereggsale" and doc.dispatch_id:
        return              # billing eggs that have already left finishes old work, like taking payment
    for field, need in RULES.get(name, ()):
        if getattr(doc, f"{field}_id"):
            related = getattr(doc, field)
            yield field, (related if isinstance(related, LayerFarm) else related.farm), need


def check(doc):
    errors = {}
    for field, farm, need in _places(doc):
        if not usable(farm, need) and not unchanged(doc, field):
            errors[field] = MESSAGES[need].format(farm=farm.name)
    if errors:
        raise ValidationError(errors)
