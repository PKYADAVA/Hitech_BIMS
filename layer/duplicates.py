"""Duplicate-entry alerts for the Layer Add pages.

The shared ``static/js/duplicate_alert.js`` asks, as a Layer document is being
filled in, whether the same one is already recorded. What makes two documents
"the same" is the short list per document type in ``IDENTITY``; a typed number
(an invoice or batch number, a cheque or UTR) is checked on its own through
``NUMBERS``.

Unlike the rest of the site this reads through ``doc_queryset``: a Layer user
is limited to their unit, farm and shed, and a duplicate warning must not tell
them about a record they could not open. Cancelled documents are ignored (a
cancelled one is not "already recorded"). The check is advisory and never
blocks a save.
"""
from datetime import datetime

from django.http import JsonResponse
from django.urls import NoReverseMatch, reverse
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_GET

from layer.models import WorkflowDocument

MAX_MATCHES = 5

#: key -> model fields that, all alike, make two documents the same one.
#: Every key is a name in ``layer.views.DOCS``; the form field has the same name.
IDENTITY = {
    "chick_receipt": ("date", "flock", "qty_received"),
    "placement": ("date", "flock", "shed", "quantity"),
    "daily_record": ("date", "flock", "shed"),
    "feed_consumption": ("date", "flock", "shed", "item"),
    "weight_record": ("date", "flock", "shed"),
    "health_event": ("date", "flock", "shed", "item"),
    "egg_collection": ("date", "flock", "shed", "round"),
    "egg_grading": ("date", "farm"),
    "egg_inspection": ("date", "flock", "shed"),
    "egg_packing": ("date", "farm", "grade", "pack_unit"),
    "egg_sale": ("date", "farm", "customer"),
    "egg_sale_return": ("date", "sale"),
    "customer_receipt": ("date", "customer", "amount"),
    "bird_sale": ("date", "flock", "customer", "birds"),
    "flock_closure": ("flock",),
    "flock_expense": ("date", "flock", "category", "amount"),
    "bird_transfer": ("date", "flock", "to_flock", "quantity"),
    "egg_transfer": ("date", "from_farm", "to_farm", "ungraded_qty"),
    "stock_verification": ("date", "farm"),
    "sales_order": ("date", "farm", "customer"),
    "egg_dispatch": ("date", "farm", "customer", "order"),
}

#: key -> (field, label, scope fields): a typed number that should not repeat,
#: and what it must be shared with to count (a supplier's invoice number is
#: only a repeat for that supplier; a cheque or UTR number is a repeat anywhere).
NUMBERS = {
    "chick_receipt": [("invoice_no", "Invoice No", ("supplier",))],
    "health_event": [("batch_no", "Batch No", ("item",))],
    "customer_receipt": [("reference", "Reference", ())],
}


def fields_for(key):
    """Every form field the page must send for ``key``, identity and numbers alike."""
    names = list(IDENTITY.get(key, ()))
    names += [f for f, _, scope in NUMBERS.get(key, ()) for f in (f, *scope)]
    return list(dict.fromkeys(names))


def _model_field(model, name):
    return model._meta.get_field(name)


def _value(model, name, raw):
    """The query value coerced for ``name``, or None when it is blank/unusable."""
    raw = (raw or "").strip()
    if not raw:
        return None
    field = _model_field(model, name)
    kind = field.get_internal_type()
    try:
        if field.is_relation:
            return int(raw)
        if kind == "DateField":
            return datetime.strptime(raw, "%Y-%m-%d").date()
        if kind in ("IntegerField", "PositiveIntegerField", "BigIntegerField",
                    "PositiveSmallIntegerField", "SmallIntegerField"):
            return int(raw)
        if kind == "DecimalField":
            from decimal import Decimal
            value = Decimal(raw)
            return value if value else None
        return raw
    except (ValueError, ArithmeticError):
        return None


def _lookup(model, name):
    return name + "_id" if _model_field(model, name).is_relation else name


def _num(value):
    text = f"{value:f}" if hasattr(value, "quantize") else str(value)
    return text.rstrip("0").rstrip(".") if "." in text else text


def _fmt(d):
    return d.strftime("%d-%m-%Y") if d else ""


def find(key, params, user, exclude=None):
    """Matches for the Layer document ``key``; [] when there is nothing to ask yet."""
    from layer.views import DOCS, doc_queryset

    cfg = DOCS.get(key)
    if cfg is None or key not in IDENTITY:
        return []
    # The user may only learn about a document type they are allowed to create.
    from user.access import user_can
    if not (user_can(user, cfg["tab"], "add") or user_can(user, cfg["tab"], "edit")):
        return []
    model = cfg["model"]
    base = (doc_queryset(cfg, user)
            .exclude(status=WorkflowDocument.CANCELLED))
    if exclude:
        base = base.exclude(pk=exclude)
    try:
        list_url = reverse(cfg["tab"])
    except NoReverseMatch:
        list_url = ""
    number_attr = cfg["number"]

    def shape(obj, text):
        try:
            url = reverse(f"layer_{key}_detail", args=[obj.pk])
        except NoReverseMatch:
            url = list_url
        return {"id": obj.pk, "date": _fmt(getattr(obj, "date", None)),
                "text": f"{getattr(obj, number_attr)} · {text}", "url": url}

    out = []
    # The identity rule: every field named must be filled in, or nothing is asked.
    values = {n: _value(model, n, params.get(n)) for n in IDENTITY[key]}
    if all(v is not None for v in values.values()):
        qs = base.filter(**{_lookup(model, n): v for n, v in values.items()})
        # Said in plain figures; the date, flock and the like are what was matched, not news.
        label = ", ".join(f"{n.replace('_', ' ')} {_num(v)}" for n, v in values.items()
                          if _model_field(model, n).get_internal_type() not in ("DateField",)
                          and not _model_field(model, n).is_relation)
        out += [shape(o, f"already recorded{' (' + label + ')' if label else ''}")
                for o in qs.order_by("-pk")[:MAX_MATCHES]]

    seen = {m["id"] for m in out}
    for name, title, scope in NUMBERS.get(key, ()):
        typed = (params.get(name) or "").strip()
        if not typed:
            continue
        lookup = {name + "__iexact": typed}
        scoped = [(s, _value(model, s, params.get(s))) for s in scope]
        if scope and not any(v is not None for _, v in scoped):
            continue
        lookup.update({_lookup(model, s): v for s, v in scoped if v is not None})
        for o in base.filter(**lookup).order_by("-pk")[:MAX_MATCHES]:
            if o.pk in seen:
                continue
            seen.add(o.pk)
            m = shape(o, f"{title} {typed} is already used")
            m["text"] = f"{title} {typed} is already used on {getattr(o, number_attr)}"
            m["number"] = True
            out.append(m)
    return out


@login_required
@require_GET
def duplicate_check(request, key):
    if key not in IDENTITY:
        return JsonResponse({"error": "Unknown entry type."}, status=404)
    raw = request.GET.get("exclude", "")
    exclude = int(raw) if raw.isdigit() else None
    return JsonResponse({"matches": find(key, request.GET, request.user, exclude)})
