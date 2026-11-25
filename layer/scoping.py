"""Which Layer branches a user may see.

Layer has its own branch master, so it cannot reuse the broiler-branch scope in
``user/services/scoping.py``. The rule mirrors it, so the two behave alike:

* administrators and superusers are never restricted;
* a user none of whose groups has a ``LayerBranchAccess`` row is not restricted
  (so adding this cannot lock an existing account out);
* otherwise the user sees the union of the branches their groups list. A row
  with no branches is a real limit that permits nothing, and is not collapsed
  into "unrestricted".

Everything below a branch (farms, sheds, flocks, documents, reports) is limited
by the branch id reached through its farm.
"""
from layer.models import LayerBranchAccess


def allowed_branch_ids(user):
    """Ids of Layer branches ``user`` may see, or ``None`` for no limit."""
    from user.access import _user_is_unrestricted

    if not user or not user.is_authenticated:
        return set()
    if _user_is_unrestricted(user):
        return None
    rows = list(LayerBranchAccess.objects.filter(group__in=user.groups.all())
                .prefetch_related("branches"))
    if not rows:
        return None
    ids = set()
    for row in rows:
        ids.update(b.pk for b in row.branches.all())
    return ids


def scope(user, qs, field="farm__branch_id"):
    """Limit ``qs`` to the user's branches; ``field`` reaches the branch id."""
    ids = allowed_branch_ids(user)
    if ids is None:
        return qs
    return qs.filter(**{f"{field}__in": ids})
