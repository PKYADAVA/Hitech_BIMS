"""Serializer factory — the DRY core for domain resources.

Instead of hand-writing a ``ModelSerializer`` per model (20+ across broiler and
hatchery alone, each nearly identical), domain modules call
:func:`serializer_factory`. It builds a ``ModelSerializer`` with:

* ``fields = "__all__"`` (or an explicit ``fields``/``exclude``),
* audit/lock fields forced read-only so clients can't spoof them,
* file/image fields rendered as **absolute URLs** (DRF does this when the
  request is in context — which the base viewset always provides), fixing the
  relative-media-URL problem the audit flagged.

A model needing a bespoke representation (nested children, computed fields) can
still declare its own serializer and pass it to ``register_model`` — the
factory is the default, not a straitjacket.
"""
from __future__ import annotations

from typing import Optional

from rest_framework import serializers

# Fields that must never be client-writable if the model has them.
_FORCE_READ_ONLY = frozenset(
    {"created_at", "updated_at", "created_on", "updated_on", "created_by",
     "modified_by", "deleted_at", "deleted_by", "is_locked"}
)


def _make_label_getter(fk_name: str):
    """A ``get_<fk>_label`` method returning the related object's ``str()``."""

    def getter(self, obj):
        rel = getattr(obj, fk_name, None)
        return str(rel) if rel is not None else None

    return getter


def _make_m2m_label_getter(m2m_name: str):
    """A ``get_<m2m>_label`` method: comma-joined ``str()`` of each related row."""

    def getter(self, obj):
        try:
            return ", ".join(str(x) for x in getattr(obj, m2m_name).all())
        except Exception:
            return ""

    return getter


def serializer_factory(
    model,
    *,
    fields: Optional[list[str]] = None,
    exclude: Optional[list[str]] = None,
    read_only: Optional[list[str]] = None,
) -> type[serializers.ModelSerializer]:
    """Return a ``ModelSerializer`` subclass for ``model``."""
    model_field_names = {f.name for f in model._meta.get_fields()}
    forced = (_FORCE_READ_ONLY & model_field_names) | set(read_only or [])

    meta_attrs: dict = {"model": model}
    if fields is not None:
        meta_attrs["fields"] = fields
    elif exclude is not None:
        meta_attrs["exclude"] = exclude
    else:
        meta_attrs["fields"] = "__all__"
    # Only mark as read-only the forced fields that are actually serialized.
    if "fields" in meta_attrs and meta_attrs["fields"] != "__all__":
        forced = forced & set(meta_attrs["fields"])
    if forced:
        meta_attrs["read_only_fields"] = sorted(forced)

    namespace: dict = {"Meta": type("Meta", (), meta_attrs)}

    # Human-readable companion for every FK/O2O: alongside the raw id (`farm`)
    # emit `farm_label` = str(related). Fixes "FK shows as id" on the client
    # for *all* relations, including ones with no endpoint of their own (feed
    # items, users, customers). Only when the field set isn't an explicit list
    # (DRF would reject declared fields not named in an explicit `fields`).
    if fields is None:
        excluded = set(exclude or [])
        for f in model._meta.get_fields():
            is_fk = getattr(f, "many_to_one", False) or getattr(f, "one_to_one", False)
            is_m2m = getattr(f, "many_to_many", False)
            if not getattr(f, "concrete", False) or f.name in excluded:
                continue
            if is_fk:
                label = f"{f.name}_label"
                namespace[label] = serializers.SerializerMethodField()
                namespace[f"get_{label}"] = _make_label_getter(f.name)
            elif is_m2m:
                label = f"{f.name}_label"
                namespace[label] = serializers.SerializerMethodField()
                namespace[f"get_{label}"] = _make_m2m_label_getter(f.name)

    return type(f"{model.__name__}Serializer", (serializers.ModelSerializer,), namespace)


# ---------------------------------------------------------------------------
# Picker serializers — identity only
# ---------------------------------------------------------------------------
#: What a picker is allowed to see of a master the user has no rights to.
#:
#: A dropdown needs an id and something to read on the row, and nothing else.
#: The full ``hr.Employee`` record carries salary, bank account, IFSC, Aadhaar
#: and date of birth; ``sales.Customer`` and ``purchase.Supplier`` carry contact
#: details and credit terms. Opening the endpoint without narrowing the row
#: would hand all of that to anyone holding a transaction tab, so the two go
#: together: :data:`user.access.PICKER_MASTERS` says who may read, this says
#: how much of the row they get.
#:
#: Keyed by ``app_label.Model``. A master reachable this way and missing here
#: is a bug, not a default — ``picker_serializer`` refuses rather than guessing
#: a field set, because guessing wrong leaks.
PICKER_FIELDS = {
    "sales.Customer": ["id", "code", "name"],
    "purchase.Supplier": ["id", "code", "name"],
    "hr.Employee": ["id", "employee_id", "full_name"],
    "account.ChartOfAccount": ["id", "code", "description"],
    "broiler.Breed": ["id", "code", "description"],
    "broiler.BirdCategory": ["id", "name"],
    "account.TermsConditions": ["id", "type", "condition"],
    # The company record also holds its tax numbers and bank account.
    "account.CompanyProfile": ["id", "name"],
    "hatchery.EggPurchase": ["id", "transaction_no"],
    "hatchery.EggGrading": ["id", "transaction_no"],
}

_picker_cache: dict[str, type[serializers.ModelSerializer]] = {}


def picker_serializer(model) -> Optional[type[serializers.ModelSerializer]]:
    """The identity-only serializer for *model*, or None if it has no entry."""
    label = f"{model._meta.app_label}.{model.__name__}"
    if label not in PICKER_FIELDS:
        return None
    if label not in _picker_cache:
        _picker_cache[label] = serializer_factory(
            model, fields=list(PICKER_FIELDS[label])
        )
    return _picker_cache[label]
