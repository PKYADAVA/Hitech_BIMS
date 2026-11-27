"""The Shed Master pages: register, detail and form.

A shed stores only what is true of the house: where it is, how big, how many birds it may hold and how it is
fitted out. Birds housed, live birds and the flocks in it are worked out from the bird ledger when the page is
drawn; the unit comes from the farm; equipment and sensors come from their own masters. Nothing here is a
second copy of a figure kept somewhere else.

Imports nothing from ``layer.views`` (which imports this module to wire the urls).
"""
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse

from layer.forms import LayerShedForm, scoped_branches, scoped_farms
from layer.models import LayerShed
from layer.scoping import open_farm_ids, scope
from layer.services import flock as flock_svc
from layer.ui import page, parse_int
from layer.views_farm import PAGE_SIZE, _crumbs, _stamp

RECENT_MOVEMENTS = 20


def shed_queryset(user):
    return scope(user, LayerShed.objects.select_related("farm__branch"))


def _used(live, capacity):
    return round(live * 100 / capacity) if capacity else None


def shed_rows(sheds):
    """Each shed with its birds and flocks, worked out for all of them in one go."""
    sheds = list(sheds)
    stats = flock_svc.shed_stats([s.pk for s in sheds])
    return [dict(stats[s.pk], shed=s, used=_used(stats[s.pk]["live"], s.capacity),
                 over=bool(s.capacity and stats[s.pk]["live"] > s.capacity)) for s in sheds]


def _kpis(user):
    """Headline figures for every shed the user may see, whatever the filters show."""
    everything = list(shed_queryset(user).values_list("pk", "is_active", "capacity"))
    stats = flock_svc.shed_stats([pk for pk, _, _ in everything])
    live = {pk: stats[pk]["live"] for pk, _, _ in everything}
    capacity = sum(c for _, _, c in everything)
    # Birds in sheds with no limit are left out of "used", which would otherwise be inflated by them.
    in_limited = sum(live[pk] for pk, _, c in everything if c)
    return {
        "sheds": len(everything), "active": sum(1 for _, on, _ in everything if on),
        "occupied": sum(1 for pk, _, _ in everything if live[pk]),
        "empty": sum(1 for pk, on, _ in everything if on and not live[pk]),
        "capacity": capacity, "birds": sum(live.values()), "utilisation": _used(in_limited, capacity),
        "over": sum(1 for pk, _, c in everything if c and live[pk] > c),
    }


@login_required
def shed_list(request):
    qs = shed_queryset(request.user)
    f = {k: (request.GET.get(k) or "").strip()
         for k in ("q", "unit", "farm", "shed_type", "housing", "occupancy", "status")}
    if f["q"]:
        qs = qs.filter(Q(code__icontains=f["q"]) | Q(name__icontains=f["q"]) | Q(farm__name__icontains=f["q"])
                       | Q(farm__branch__name__icontains=f["q"]))
    if parse_int(f["unit"]):
        qs = qs.filter(farm__branch_id=int(f["unit"]))
    if parse_int(f["farm"]):
        qs = qs.filter(farm_id=int(f["farm"]))
    if f["shed_type"] in dict(LayerShed.SHED_TYPES):
        qs = qs.filter(shed_type=f["shed_type"])
    if f["housing"] in dict(LayerShed.HOUSING):
        qs = qs.filter(housing=f["housing"])
    if f["status"] in ("active", "inactive"):
        qs = qs.filter(is_active=(f["status"] == "active"))
    if f["occupancy"] == "occupied":
        qs = qs.filter(pk__in=flock_svc.occupied_shed_ids())
    elif f["occupancy"] == "empty":
        qs = qs.exclude(pk__in=flock_svc.occupied_shed_ids())

    pg = Paginator(qs, PAGE_SIZE).get_page(request.GET.get("page"))
    open_farms = open_farm_ids(request.user)
    return page(request, "layer_shed_list.html", "layer_shed_list", {
        "may_add_here": open_farms is None or bool(open_farms),
        "page_obj": pg, "rows": shed_rows(pg.object_list), "f": f, "kpis": _kpis(request.user),
        "units": scoped_branches(request.user), "farms": scoped_farms(request.user).order_by("name"),
        "shed_types": LayerShed.SHED_TYPES, "housings": LayerShed.HOUSING,
        "multi_url": reverse("layer_shed_multi"), "quick_form": LayerShedForm(user=request.user),
        "breadcrumb": _crumbs(("Sheds", reverse("layer_shed_list")))})


@login_required
def shed_form(request, pk=None):
    obj = get_object_or_404(shed_queryset(request.user), pk=pk) if pk else None
    # The form writes into the instance it is given, even when it is refused, so the page reads a second copy.
    shown = get_object_or_404(shed_queryset(request.user), pk=pk) if pk else None
    form = LayerShedForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        inst = form.save(commit=False)
        _stamp(inst, request.user, creating=obj is None)
        inst.save()
        form.save_m2m()
        messages.success(request, f"Shed {inst.name} saved.")
        return redirect("layer_shed_detail", pk=inst.pk)
    trail = [("Sheds", reverse("layer_shed_list"))]
    if shown:
        trail += [(shown.name, reverse("layer_shed_detail", args=[shown.pk])), ("Edit", None)]
    else:
        trail += [("New shed", None)]
    return page(request, "layer_shed_form.html", "layer_shed_list", {
        "form": form, "obj": shown, "title": f"{'Edit' if shown else 'Add'} Shed", "breadcrumb": _crumbs(*trail)})


@login_required
def shed_detail(request, pk):
    shed = get_object_or_404(shed_queryset(request.user), pk=pk)
    row = shed_rows([shed])[0]
    for held in row["flocks"]:
        held["age_weeks"] = held["flock"].age_weeks()
    movements = (shed.ledger.select_related("flock", "created_by").prefetch_related("source")
                 .order_by("-date", "-id")[:RECENT_MOVEMENTS])
    return page(request, "layer_shed_detail.html", "layer_shed_list", {
        "shed": shed, "row": row, "free": max(shed.capacity - row["live"], 0) if shed.capacity else None,
        "movements": movements,
        "equipment": shed.equipment.filter(is_active=True).order_by("equipment_type", "name"),
        "sensors": shed.sensors.filter(is_active=True).select_related("sensor"),
        "breadcrumb": _crumbs(("Sheds", reverse("layer_shed_list")),
                              (shed.farm.name, reverse("layer_farm_detail", args=[shed.farm_id])),
                              (shed.name, None))})
