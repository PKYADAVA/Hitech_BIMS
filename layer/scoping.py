"""Which Layer units, farms and sheds a user may see.

Layer has its own unit, farm and shed masters, so it cannot reuse the broiler-branch scope in
``user/services/scoping.py``. The rules mirror it, so the two behave alike:

* administrators and superusers are never limited;
* a group can have a unit list, a farm list and a shed list. Within one group each narrows the one
  above it: farms listed outside the group's units give nothing, and so do sheds outside its farms.
  No list means that level is not limited; a list with nothing in it permits nothing;
* a user none of whose groups has any list is not limited (so adding this cannot lock an existing
  account out);
* a person given their own lists on Layer's Access page (``LayerUserAccess.own_places``) is limited by
  those alone, narrowing one another in the same way; their groups' lists then count for nothing;
* otherwise the user sees everything that any one of their limited groups allows. A group with no
  list adds nothing to that, and does not lift the limit.

A shed list also narrows the farms to those of the listed sheds. It limits what belongs to a shed
(its records, its ledger, the shed itself). What belongs to a whole farm (grading, egg sales, stock
counts) follows the farm.

Birds can move between farms, so a record about a shed belongs to the shed's farm, never the flock's.
A flock is seen by anyone who may see a farm or shed it has ever had birds in (or its starting farm
while it has not been housed), so a farm keeps its past records after the birds leave. What concerns
the whole flock (editing it, chick receipts, closure, expenses, budget) can be added or changed only
by someone who may see a farm the flock is on now, or was last on. A move between farms is seen from
either end and changed only with both. ``scope(..., change=True)`` asks for what may be changed.

``RULES`` says how each kind of record reaches its farm and shed. Everything that lists, opens or
offers Layer records goes through ``scope``, so a record type missing from the table raises an error
instead of being shown to everybody.
"""
from django.db.models import Exists, F, OuterRef, Q

from layer.models import (LayerBirdLedger, LayerBranchAccess, LayerFarm, LayerFarmAccess, LayerFlock, LayerShed,
                          LayerShedAccess, LayerUserAccess)

#: How each model is limited. ``unit`` / ``farm`` / ``flock`` name the lookup that reaches the unit, farm or
#: flock id; every lookup in ``sheds`` must reach a permitted shed; ``optional_shed`` may also be empty.
_SHED_RECORD = {"farm": "shed__farm_id", "sheds": ("shed_id",)}          # the farm it happened on
_FLOCK_RECORD = {"flock": "flock_id"}
_FARM_RECORD = {"farm": "farm_id"}

RULES = {
    "layerbranch": {"unit": "pk"},
    "layerfarm": {"farm": "pk"},
    "layershed": {"farm": "farm_id", "sheds": ("pk",)},
    "layerflock": {"flock": "pk"},
    "layershedsensor": {"farm": "shed__farm_id", "sheds": ("shed_id",)},
    "layerequipment": {"farm": "farm_id", "optional_shed": "shed_id"},
    # about a whole flock
    "layerflockbudget": _FLOCK_RECORD,
    "layerchickreceipt": _FLOCK_RECORD,
    "layerflockclosure": _FLOCK_RECORD,
    "layerflockexpense": _FLOCK_RECORD,
    # about a flock in one shed
    "layerplacement": _SHED_RECORD,
    "layerdailyrecord": _SHED_RECORD,
    "layerfeedconsumption": _SHED_RECORD,
    "layerweightrecord": _SHED_RECORD,
    "layerhealthevent": _SHED_RECORD,
    "layereggcollection": _SHED_RECORD,
    "layeregginspection": _SHED_RECORD,
    "layerbirdsale": _SHED_RECORD,
    # a move needs both of its ends: whoever may change it changes both sheds
    "layerbirdtransfer": {"farm": "from_shed__farm_id", "sheds": ("from_shed_id", "to_shed_id"),
                          "ends": ("from_shed", "to_shed")},
    # about a whole farm
    "layeregggrading": _FARM_RECORD,
    "layereggpacking": _FARM_RECORD,
    "layereggsale": _FARM_RECORD,
    "layercustomerreceipt": _FARM_RECORD,
    "layersalesorder": _FARM_RECORD,
    "layereggdispatch": _FARM_RECORD,
    "layerstockverification": _FARM_RECORD,
    "layereggsalereturn": {"farm": "sale__farm_id"},
    "layereggtransfer": {"farm": "from_farm_id"},          # the sending farm's document
}


class Access:
    """What a limited user may reach. Built fresh each time: an access change applies at once."""

    def __init__(self):
        self.units, self.farms, self.sheds = set(), set(), set()
        self.shed_limited = False
        #: Units the user may add a farm to, and farms they may add a shed to. Under a farm or shed list
        #: a new one would be outside the list, and out of the sight of the person who added it.
        self.open_units, self.open_farms = set(), set()


def _lists(model, field, group_ids):
    """``{group id: the ids it lists}`` for the groups that have a row of this kind."""
    return {row.group_id: {o.pk for o in getattr(row, field).all()}
            for row in model.objects.filter(group_id__in=group_ids).prefetch_related(field)}


def access_for(user):
    """What ``user`` is limited to, or ``None`` for no limit."""
    from user.access import _user_is_unrestricted

    if not user or not user.is_authenticated:
        return Access()
    if _user_is_unrestricted(user):
        return None
    own = LayerUserAccess.objects.filter(user=user, own_places=True).first()
    if own is not None:
        return access_of_own(own)
    return access_of_groups(list(user.groups.values_list("pk", flat=True)))


def access_of_own(own):
    """What a person's own lists add up to, or ``None`` if they limit nothing."""
    levels = []
    for limited, listed in ((own.limit_units, own.units), (own.limit_farms, own.farms),
                            (own.limit_sheds, own.sheds)):
        levels.append({"own": set(listed.values_list("pk", flat=True))} if limited else {})
    return _combine(*levels)


def access_of_groups(group_ids):
    """What the lists of these groups add up to, or ``None`` if none of them has a list."""
    return _combine(_lists(LayerBranchAccess, "branches", group_ids), _lists(LayerFarmAccess, "farms", group_ids),
                    _lists(LayerShedAccess, "sheds", group_ids))


def _combine(units, farms, sheds):
    """``units`` / ``farms`` / ``sheds``: ``{holder: ids}`` for each holder that has a list at that level."""
    limited = set(units) | set(farms) | set(sheds)
    if not limited:
        return None

    unit_of = dict(LayerFarm.objects.values_list("pk", "branch_id"))
    farm_of = dict(LayerShed.objects.values_list("pk", "farm_id"))
    access = Access()
    access.shed_limited = bool(sheds)
    for group in limited:
        my_farms = {f for f, unit in unit_of.items()
                    if (group not in units or unit in units[group]) and (group not in farms or f in farms[group])}
        if group in sheds:
            my_sheds = {s for s in sheds[group] if farm_of.get(s) in my_farms}
            my_farms = {farm_of[s] for s in my_sheds}
        else:
            my_sheds = {s for s, f in farm_of.items() if f in my_farms}
            access.open_farms |= my_farms
        access.farms |= my_farms
        access.sheds |= my_sheds
        if group in farms or group in sheds:
            access.units |= {unit_of[f] for f in my_farms}
        else:
            access.units |= units[group]                     # a whole unit, farms or none
            access.open_units |= units[group]
    return access


def allowed_branch_ids(user):
    """Ids of Layer units ``user`` may see, or ``None`` for no limit."""
    access = access_for(user)
    return None if access is None else access.units


def allowed_farm_ids(user):
    access = access_for(user)
    return None if access is None else access.farms


def allowed_shed_ids(user):
    """Ids of the sheds ``user`` may see, or ``None`` if they are not limited. Records are narrowed by
    ``scope``; this is for figures added up shed by shed, which must be narrowed by a farm or unit limit as
    much as by a shed list: a flock can have birds on two farms."""
    access = access_for(user)
    return None if access is None else access.sheds


def open_unit_ids(user):
    """Units ``user`` may add a farm to, or ``None`` for any."""
    access = access_for(user)
    return None if access is None else access.open_units


def open_farm_ids(user):
    """Farms ``user`` may add a shed to, or ``None`` for any."""
    access = access_for(user)
    return None if access is None else access.open_farms


def _visible_flocks(access):
    housed = LayerBirdLedger.objects.filter(flock=OuterRef("pk"))
    mine = housed.filter(shed_id__in=access.sheds) if access.shed_limited else housed.filter(
        shed__farm_id__in=access.farms)
    return LayerFlock.objects.filter(
        Q(Exists(mine)) | (~Q(Exists(housed)) & Q(farm_id__in=access.farms))).values("pk")


def _changeable_flocks(access):
    """Of the flocks seen, those on a permitted farm now (or last on one, if it holds none)."""
    from layer.services.flock import farm_ids_on

    return [f.pk for f in LayerFlock.objects.filter(pk__in=_visible_flocks(access))
            if farm_ids_on(f) & access.farms]


def _transfers(access, qs, rule, change):
    """Within a farm a move needs both sheds, as ever. Between farms either end may look; changing needs both."""
    def end(name):
        wanted = Q(**{f"{name}__farm_id__in": access.farms})
        if access.shed_limited:
            wanted &= Q(**{f"{name}_id__in": access.sheds})
        return wanted

    source, target = rule["ends"]
    both = end(source) & end(target)
    if change:
        return qs.filter(both)
    crossing = ~Q(**{f"{source}__farm_id": F(f"{target}__farm_id")})
    return qs.filter(both | (crossing & (end(source) | end(target))))


def scope(user, qs, change=False):
    """Limit ``qs``, a queryset of any model in ``RULES``, to what ``user`` may see - or, with ``change``,
    to what they may edit, act on or delete."""
    rule = RULES[qs.model._meta.model_name]                  # an unknown model must fail, not pass
    access = access_for(user)
    if access is None:
        return qs
    if "unit" in rule:
        return qs.filter(**{f"{rule['unit']}__in": access.units})
    if "flock" in rule:
        return qs.filter(**{f"{rule['flock']}__in":
                            _changeable_flocks(access) if change else _visible_flocks(access)})
    if "ends" in rule:
        return _transfers(access, qs, rule, change)
    qs = qs.filter(**{f"{rule['farm']}__in": access.farms})
    if access.shed_limited:
        for lookup in rule.get("sheds", ()):
            qs = qs.filter(**{f"{lookup}__in": access.sheds})
        lookup = rule.get("optional_shed")
        if lookup:
            qs = qs.filter(Q(**{f"{lookup}__isnull": True}) | Q(**{f"{lookup}__in": access.sheds}))
    return qs
