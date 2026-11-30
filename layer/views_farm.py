"""The Farm Master pages: register, detail, form, photos and documents.

Unit -> Farm -> Shed -> Flock. A farm stores only what is true of the place; every number shown about it
(sheds, capacity, birds, flocks) is worked out from the sheds and the bird ledger at the moment the page is
drawn, so nothing here can drift from the documents. Capacity is the sum of the farm's shed capacities and
is deliberately not a second stored number.

Imports nothing from ``layer.views`` (which imports this module to wire the urls).
"""
import os

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Exists, F, Func, IntegerField, OuterRef, Prefetch, Q, Subquery, Sum
from django.db.models.functions import Coalesce
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_POST

from hr.models import Employee
from layer.attachments import FarmStore
from layer.forms import LayerFarmDocumentForm, LayerFarmForm, LayerFarmPhotoForm, scoped_branches, scoped_farms
from layer.models import (LayerBirdLedger, LayerFarm, LayerFarmDocument, LayerFarmPhoto, LayerFlock, LayerShed)
from layer.scoping import access_for, allowed_shed_ids, open_unit_ids, scope
from layer.services import flock as flock_svc
from layer.ui import listed, page, parse_int


def farm_queryset(user):
    """The user's farms with their sheds, capacity, live birds and active flocks worked out.

    Live birds are the sum of the bird ledger over the farm's sheds (never a stored number); capacity is the
    sum of its sheds' capacities. Each figure is its own subquery, so none multiplies another. For a user
    held to some sheds, every figure covers those sheds only, matching what they can open."""
    sheds = scope(user, LayerShed.objects.filter(farm=OuterRef("pk")))
    held = LayerBirdLedger.objects.filter(shed__farm=OuterRef("pk"))
    my_sheds = allowed_shed_ids(user)
    if my_sheds is not None:
        held = held.filter(shed_id__in=my_sheds)
    # on this farm now: birds in its sheds - or, holding none anywhere, started here
    here = (LayerBirdLedger.objects.filter(flock=OuterRef("pk"), shed__farm=OuterRef(OuterRef("pk")))
            .values("flock").annotate(n=Sum("quantity")).filter(n__gt=0))
    anywhere = (LayerBirdLedger.objects.filter(flock=OuterRef("pk")).values("flock")
                .annotate(n=Sum("quantity")).filter(n__gt=0))
    flocks = scope(user, LayerFlock.objects.filter(
        Q(Exists(here)) | (Q(farm=OuterRef("pk")) & ~Q(Exists(anywhere))), status=LayerFlock.ACTIVE))
    return scoped_farms(user).select_related("branch", "manager", "supervisor").annotate(
        shed_count=Coalesce(Subquery(
            sheds.values("farm").annotate(v=Count("pk")).values("v")[:1], output_field=IntegerField()), 0),
        total_capacity=Coalesce(Subquery(
            sheds.values("farm").annotate(v=Sum("capacity")).values("v")[:1], output_field=IntegerField()), 0),
        live_birds=Coalesce(Subquery(
            held.values("shed__farm").annotate(v=Sum("quantity")).values("v")[:1],
            output_field=IntegerField()), 0),
        active_flocks=Coalesce(Subquery(
            flocks.order_by().annotate(v=Func(F("pk"), function="COUNT")).values("v"),
            output_field=IntegerField()), 0))


def _stamp(obj, user, creating):
    if creating:
        obj.created_by = user
    obj.modified_by = user


def _crumbs(*trail):
    """Breadcrumb list for base.html: (label, url) pairs, the last one being the current page."""
    out = [{"label": "Layer", "url": reverse("layer_dashboard")}]
    for i, (label, url) in enumerate(trail):
        out.append({"label": label, "url": url, "current": i == len(trail) - 1})
    return out


# ==========================================================================
# register
# ==========================================================================
@login_required
def farm_list(request):
    base = farm_queryset(request.user)
    f = {k: (request.GET.get(k) or "").strip() for k in ("q", "unit", "farm_type", "status", "manager")}
    qs = base
    if f["q"]:
        qs = qs.filter(Q(code__icontains=f["q"]) | Q(name__icontains=f["q"]) | Q(branch__name__icontains=f["q"])
                       | Q(district__icontains=f["q"]) | Q(state__icontains=f["q"]) | Q(address__icontains=f["q"]))
    if parse_int(f["unit"]):
        qs = qs.filter(branch_id=int(f["unit"]))
    if f["farm_type"] in dict(LayerFarm.FARM_TYPES):
        qs = qs.filter(farm_type=f["farm_type"])
    if f["status"] in ("active", "inactive"):
        qs = qs.filter(is_active=(f["status"] == "active"))
    if parse_int(f["manager"]):
        qs = qs.filter(manager_id=int(f["manager"]))

    # The headline figures are for everything the user may see, not just the filtered rows.
    everything = list(base.values_list("is_active", "shed_count", "total_capacity", "live_birds", "active_flocks"))
    kpis = {
        "farms": len(everything), "active": sum(1 for r in everything if r[0]),
        "sheds": sum(r[1] for r in everything), "capacity": sum(r[2] for r in everything),
        "birds": sum(r[3] for r in everything), "flocks": sum(r[4] for r in everything),
    }
    kpis["utilisation"] = round(kpis["birds"] * 100 / kpis["capacity"]) if kpis["capacity"] else None

    qs = qs.prefetch_related(
        Prefetch("photos", queryset=LayerFarmPhoto.objects.select_related("uploaded_by")),
        Prefetch("documents", queryset=LayerFarmDocument.objects.select_related("uploaded_by")))
    pg, more = listed(qs)
    for farm in pg:
        farm.files = FarmStore(farm).items()
    managers = Employee.objects.filter(pk__in=base.exclude(manager__isnull=True).values("manager_id")).order_by("full_name")
    open_units = open_unit_ids(request.user)
    return page(request, "layer_farm_list.html", "layer_farm_list", {
        "may_add_here": open_units is None or bool(open_units),
        "rows": pg, "more": more, "f": f, "kpis": kpis, "units": scoped_branches(request.user),
        "managers": managers, "farm_types": LayerFarm.FARM_TYPES, "breadcrumb": _crumbs(("Farms", reverse("layer_farm_list"))),
        "quick_form": LayerFarmForm(user=request.user),
        "attach_kinds": FarmStore.kinds, "attach_default": FarmStore.default_kind})


# ==========================================================================
# form
# ==========================================================================
@login_required
def farm_form(request, pk=None):
    obj = get_object_or_404(scoped_farms(request.user), pk=pk) if pk else None
    form = LayerFarmForm(request.POST or None, instance=obj, user=request.user)
    if request.method == "POST" and form.is_valid():
        inst = form.save(commit=False)
        _stamp(inst, request.user, creating=obj is None)
        inst.save()
        form.save_m2m()
        messages.success(request, f"Farm {inst.name} saved.")
        return redirect("layer_farm_detail", pk=inst.pk)
    trail = [("Farms", reverse("layer_farm_list"))]
    if obj:
        trail += [(obj.name, reverse("layer_farm_detail", args=[obj.pk])), ("Edit", None)]
    else:
        trail += [("New farm", None)]
    return page(request, "layer_farm_form.html", "layer_farm_list", {
        "form": form, "obj": obj, "title": f"{'Edit' if obj else 'Add'} Farm", "breadcrumb": _crumbs(*trail)})


# ==========================================================================
# detail
# ==========================================================================
@login_required
def farm_detail(request, pk):
    farm = get_object_or_404(farm_queryset(request.user), pk=pk)
    ledger = {r["shed_id"]: r["n"] for r in LayerBirdLedger.objects.filter(shed__farm=farm)
              .values("shed_id").annotate(n=Sum("quantity"))}
    by_flock = {}
    for r in (LayerBirdLedger.objects.filter(shed__farm=farm).values("shed_id", "flock__name")
              .annotate(n=Sum("quantity")).filter(n__gt=0)):
        by_flock.setdefault(r["shed_id"], []).append((r["flock__name"], r["n"]))
    sheds = []
    for s in scope(request.user, LayerShed.objects.filter(farm=farm)).order_by("name"):
        live = ledger.get(s.pk, 0)
        sheds.append({"shed": s, "live": live, "flocks": by_flock.get(s.pk, []),
                      "util": round(live * 100 / s.capacity) if s.capacity else None})
    my_sheds = allowed_shed_ids(request.user)
    active = scope(request.user, LayerFlock.objects.filter(status=LayerFlock.ACTIVE))
    flocks = []
    for fl in flock_svc.flocks_on_farm(active, farm.pk).select_related("breed").order_by("name"):
        # the birds of it on this farm (a flock being moved has some elsewhere), within the user's sheds
        here = fl.ledger.filter(shed__farm=farm)
        if my_sheds is not None:
            here = here.filter(shed_id__in=my_sheds)
        flocks.append({"flock": fl, "live": here.aggregate(t=Sum("quantity"))["t"] or 0})
    utilisation = round(farm.live_birds * 100 / farm.total_capacity) if farm.total_capacity else None
    return page(request, "layer_farm_detail.html", "layer_farm_list", {
        "farm": farm, "sheds": sheds, "flocks": flocks, "utilisation": utilisation,
        # a farm or unit limit shows all of a farm's sheds; only a shed list leaves some of them out
        "shed_limited": bool(getattr(access_for(request.user), "shed_limited", False)),
        "photos": farm.photos.select_related("uploaded_by"), "documents": farm.documents.select_related("uploaded_by"),
        "doc_form": LayerFarmDocumentForm(), "breadcrumb": _crumbs(("Farms", reverse("layer_farm_list")), (farm.name, None))})


# ==========================================================================
# photos and documents
# ==========================================================================
def _farm_or_404(request, pk):
    return get_object_or_404(scoped_farms(request.user), pk=pk)


@login_required
@require_POST
def farm_photo_add(request, pk):
    farm = _farm_or_404(request, pk)
    files = request.FILES.getlist("images")
    if not files:
        messages.error(request, "Choose at least one photograph.")
        return redirect("layer_farm_detail", pk=farm.pk)
    caption = (request.POST.get("caption") or "").strip()[:120]
    saved = 0
    for upload in files:
        form = LayerFarmPhotoForm({"caption": caption}, {"image": upload})
        if not form.is_valid():
            messages.error(request, f"{upload.name}: " + " ".join(e for errs in form.errors.values() for e in errs))
            continue
        photo = form.save(commit=False)
        photo.farm, photo.uploaded_by = farm, request.user
        photo.save()
        saved += 1
    if saved:
        messages.success(request, f"{saved} photo(s) added.")
    return redirect("layer_farm_detail", pk=farm.pk)


@login_required
@require_POST
def farm_photo_delete(request, pk, photo_pk):
    farm = _farm_or_404(request, pk)
    photo = get_object_or_404(LayerFarmPhoto, pk=photo_pk, farm=farm)
    photo.image.delete(save=False)
    photo.delete()
    messages.success(request, "Photo removed.")
    return redirect("layer_farm_detail", pk=farm.pk)


@login_required
@require_POST
def farm_document_add(request, pk):
    farm = _farm_or_404(request, pk)
    form = LayerFarmDocumentForm(request.POST, request.FILES)
    if form.is_valid():
        doc = form.save(commit=False)
        doc.farm, doc.uploaded_by = farm, request.user
        doc.save()
        messages.success(request, f"{doc.title} added.")
    else:
        for errs in form.errors.values():
            for e in errs:
                messages.error(request, e)
    return redirect("layer_farm_detail", pk=farm.pk)


@login_required
@require_POST
def farm_document_delete(request, pk, doc_pk):
    farm = _farm_or_404(request, pk)
    doc = get_object_or_404(LayerFarmDocument, pk=doc_pk, farm=farm)
    doc.file.delete(save=False)
    doc.delete()
    messages.success(request, "Document removed.")
    return redirect("layer_farm_detail", pk=farm.pk)


@login_required
def farm_document_download(request, pk, doc_pk):
    """Hand a document over only to someone who may see the farm: it lives in private storage."""
    farm = _farm_or_404(request, pk)
    doc = get_object_or_404(LayerFarmDocument, pk=doc_pk, farm=farm)
    try:
        handle = doc.file.open("rb")
    except (FileNotFoundError, ValueError, OSError):
        raise Http404("The file is missing.")
    return FileResponse(handle, as_attachment=True, filename=os.path.basename(doc.file.name))
