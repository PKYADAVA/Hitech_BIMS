"""Who may use the module, and whose devices they may see.

The permissions are Django's own, on the existing roles (groups). Superusers and Admin roles hold all
of them. A branch or warehouse limit on the viewer narrows what they see to those employees.
"""
from django.contrib.auth.models import Group, User

from . import services
from .models import SecurityLog

PERMISSIONS = list(SecurityLog._meta.permissions)
CODES = [code for code, _ in PERMISSIONS]

#: Offered on the role grid for roles of these names; nothing is given until somebody saves it.
SUGGESTED = {
    "HR Manager": ["devices.view", "sessions.view", "audit.view"],
    "Branch Manager": ["devices.view", "sessions.view"],
}

#: Which of them opens each tab.
TAB_PERMISSIONS = {
    "signed_in_devices": ("sessions.view", "devices.view"),
    "sign_in_rules": ("rules.manage",),
    "device_policy": ("policies.manage",),
}


def has(user, code: str) -> bool:
    if not user or not user.is_authenticated:
        return False
    return services.is_admin(user) or user.has_perm(f"security.{code}")


def held(user) -> list:
    return [code for code in CODES if has(user, code)]


def open_tabs(user) -> set:
    return {tab for tab, codes in TAB_PERMISSIONS.items() if any(has(user, c) for c in codes)}


def visible_users(viewer):
    """The users whose devices ``viewer`` may see, as a queryset of ids, or None for everyone."""
    from inventory.models import Mapping
    from user.services.scoping import allowed_ids

    if services.is_admin(viewer):
        return None
    warehouses = allowed_ids(viewer, "sectors")
    branches = allowed_ids(viewer, "branches")
    if warehouses is None and branches is None:
        return None
    if branches is not None:
        mapped = set(Mapping.objects.filter(type=Mapping.TYPE_SECTOR_BRANCH, to_id__in=branches)
                     .values_list("from_id", flat=True))
        warehouses = mapped if warehouses is None else set(warehouses) & mapped
    return (User.objects.filter(employee__warehouse_id__in=warehouses).values_list("pk", flat=True)
            | User.objects.filter(pk=viewer.pk).values_list("pk", flat=True))


def narrow(viewer, queryset, field="user_id"):
    users = visible_users(viewer)
    return queryset if users is None else queryset.filter(**{f"{field}__in": users})


def role_grants() -> list:
    """Every role with the module permissions it holds."""
    rows = []
    for group in Group.objects.order_by("name").prefetch_related("permissions__content_type"):
        codes = [p.codename for p in group.permissions.all() if p.content_type.app_label == "security"]
        rows.append({"id": group.pk, "name": group.name, "codes": codes,
                     "suggested": SUGGESTED.get(group.name, [])})
    return rows
