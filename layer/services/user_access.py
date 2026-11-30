"""A person's own Layer screen ticks, as the User module's permission check asks for them.

Only Layer's screens are ruled here. Someone with personal permissions for the whole ERP is not: the User
module's own list answers for them (Layer's Access page edits the Layer rows of that list instead).
"""
from layer.registry import MODULE

#: What a tick carries with it, as the ERP reads an unset Save, Update or Upload column.
CARRIES = {"add": ("save", "upload"), "edit": ("update", "upload")}


def layer_codes():
    """Every Layer screen's tab code."""
    return frozenset(tab[0] for section in MODULE["sections"] for tab in section["tabs"])


def rights_of(ticks):
    """Everything a row's ticks grant. Any tick lets the person open the screen."""
    held = set(ticks)
    for tick in ticks:
        held.update(CARRIES.get(tick, ()))
    if held:
        held.add("view")
    return held


def screen_rights(user):
    """``None`` unless the person has their own Layer screen ticks; else ``{tab code: rights held}``. A screen
    that is not in the answer is closed to them."""
    from layer.models import LayerUserAccess, LayerUserScreenPermission

    if not LayerUserAccess.objects.filter(user=user, own_screens=True).exists():
        return None
    found = {}
    for row in LayerUserScreenPermission.objects.filter(user=user):
        ticks = [column for column in LayerUserScreenPermission.COLUMNS if getattr(row, f"can_{column}")]
        if ticks:
            found[row.tab_code] = rights_of(ticks)
    return found
