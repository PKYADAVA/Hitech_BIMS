"""The approval workflow: Draft -> Submitted -> [Verified] -> [Approved] -> Posted.

Which optional steps a document type needs is data (``LayerWorkflowConfig``);
who may perform each step is data (``LayerWorkflowPermission``). A document's
own side effects live on the model as ``on_post`` / ``on_cancel`` hooks, so
this module knows nothing about birds or stock.

Every transition runs in one transaction, re-reads the document under a row
lock, and refuses when the document is not in the state the step requires -
so two people clicking at once cannot both succeed.
"""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from layer.models import (LayerDocumentLog, LayerUserAccess, LayerUserWorkflowPermission, LayerWorkflowConfig,
                          LayerWorkflowPermission)
from layer.models import WorkflowDocument as W

ACTIONS = ("submit", "verify", "approve", "post", "cancel", "export", "edit", "delete")


def _unrestricted(user):
    from user.access import _user_is_unrestricted
    return bool(user and user.is_authenticated and _user_is_unrestricted(user))


def can(user, doc_type, action):
    """Whether ``user`` may perform workflow ``action`` on a document type.

    Admins and superusers always may. Someone given their own approval rights on
    Layer's Access page has exactly those. Everyone else needs a grant from at least
    one of their groups. Unlike the tab matrix this is closed by default,
    because a new approval right has no existing accounts to keep working.
    """
    if action not in ACTIONS:
        raise ValueError(action)
    if not user or not user.is_authenticated:
        return False
    if _unrestricted(user):
        return True
    wanted = {"doc_type": doc_type, f"can_{action}": True}
    if LayerUserAccess.objects.filter(user=user, own_approvals=True).exists():
        return LayerUserWorkflowPermission.objects.filter(user=user, **wanted).exists()
    return LayerWorkflowPermission.objects.filter(group__in=user.groups.all(), **wanted).exists()


def _postable_from(cfg):
    if cfg.require_approve:
        return (W.APPROVED,)
    if cfg.require_verify:
        return (W.VERIFIED,)
    return (W.SUBMITTED,)


def _can_review(user, doc_type):
    return any(can(user, doc_type, a) for a in ("verify", "approve", "post"))


def _own_entry(doc, user):
    return user.pk is not None and user.pk in (doc.created_by_id, doc.submitted_by_id)


def _barred(doc, user, cfg):
    """Whether the type wants a second person and ``user`` is the first one. Admins are not excused: a
    check anyone can give to their own entry is no check."""
    return cfg.separate_checker and _own_entry(doc, user)


def checker_note(doc, user):
    """Why ``user`` is not offered the checking step this document is waiting for; "" when that is not why."""
    cfg = LayerWorkflowConfig.for_doc(doc.DOC_TYPE)
    waiting = None
    if cfg.require_verify and doc.status == W.SUBMITTED:
        waiting = "verify"
    elif cfg.require_approve and doc.status == (W.VERIFIED if cfg.require_verify else W.SUBMITTED):
        waiting = "approve"
    if waiting and _barred(doc, user, cfg) and can(user, doc.DOC_TYPE, waiting):
        return f"Another user must {waiting} this: you created or submitted it."
    return ""


def available_actions(doc, user):
    """Actions the user can take on this document right now, in button order."""
    cfg = LayerWorkflowConfig.for_doc(doc.DOC_TYPE)
    s, t, out = doc.status, doc.DOC_TYPE, []
    if s == W.DRAFT and can(user, t, "submit"):
        out.append("submit")
    may_check = not _barred(doc, user, cfg)
    if s == W.SUBMITTED and cfg.require_verify and may_check and can(user, t, "verify"):
        out.append("verify")
    approvable = W.VERIFIED if cfg.require_verify else W.SUBMITTED
    if cfg.require_approve and s == approvable and may_check and can(user, t, "approve"):
        out.append("approve")
    if s in _postable_from(cfg) and can(user, t, "post"):
        out.append("post")
    if s in (W.SUBMITTED, W.VERIFIED, W.APPROVED) and _can_review(user, t):
        out.append("reject")
    if s in (W.SUBMITTED, W.VERIFIED, W.APPROVED, W.POSTED) and can(user, t, "cancel"):
        out.append("cancel")
    return out


def _stamp(doc, who, when, user):
    setattr(doc, f"{who}_by", user)
    setattr(doc, f"{who}_at", when)


def _require(ok, doc, verb):
    if not ok:
        raise ValidationError(
            f"{doc} is {doc.get_status_display().lower()} and cannot be {verb} from there.")


@transaction.atomic
def transition(doc, action, user, reason=""):
    """Apply one workflow step and return the refreshed document."""
    allowed = _can_review(user, doc.DOC_TYPE) if action == "reject" else can(user, doc.DOC_TYPE, action)
    if not allowed:
        raise PermissionDenied(f"You are not allowed to {action} this document.")

    doc = type(doc).objects.select_for_update().get(pk=doc.pk)
    cfg = LayerWorkflowConfig.for_doc(doc.DOC_TYPE)
    now = timezone.now()
    s = doc.status
    doc._workflow_write = True
    try:
        _apply(doc, action, user, reason, cfg, now, s)
        doc.modified_by = user
        doc.save()
    finally:
        # The unlock is for this transition only. Left set, the returned
        # instance would let a posted document be edited in place.
        doc._workflow_write = False
    return doc


def _apply(doc, action, user, reason, cfg, now, s):
    if action in ("verify", "approve") and _barred(doc, user, cfg):
        raise PermissionDenied(f"Another user must {action} this document: you created or submitted it.")
    if action == "submit":
        _require(s == W.DRAFT, doc, "submitted")
        doc.full_clean()
        doc.status = W.SUBMITTED
        _stamp(doc, "submitted", now, user)
        doc.reject_reason = ""
    elif action == "verify":
        _require(cfg.require_verify and s == W.SUBMITTED, doc, "verified")
        doc.status = W.VERIFIED
        _stamp(doc, "verified", now, user)
    elif action == "approve":
        _require(cfg.require_approve and s == (W.VERIFIED if cfg.require_verify else W.SUBMITTED),
                 doc, "approved")
        doc.status = W.APPROVED
        _stamp(doc, "approved", now, user)
    elif action == "post":
        _require(s in _postable_from(cfg), doc, "posted")
        doc.full_clean()
        doc.on_post(user)
        doc.status = W.POSTED
        _stamp(doc, "posted", now, user)
    elif action == "reject":
        _require(s in (W.SUBMITTED, W.VERIFIED, W.APPROVED), doc, "returned to draft")
        if not reason.strip():
            raise ValidationError("Give a reason for returning the document.")
        doc.status = W.DRAFT
        doc.reject_reason = reason.strip()[:255]
        for who in ("submitted", "verified", "approved"):
            _stamp(doc, who, None, None)
    elif action == "cancel":
        _require(s in (W.SUBMITTED, W.VERIFIED, W.APPROVED, W.POSTED), doc, "cancelled")
        if not reason.strip():
            raise ValidationError("Give a reason for cancelling the document.")
        if s == W.POSTED:
            doc.on_cancel(user)
        doc.status = W.CANCELLED
        doc.cancel_reason = reason.strip()[:255]
        _stamp(doc, "cancelled", now, user)
    else:
        raise ValueError(action)


# --------------------------------------------------------------------------
# correcting a document after it has been posted
# --------------------------------------------------------------------------
def can_amend(doc, user):
    """A posted document may be edited in place by someone holding the edit right."""
    return doc.status == W.POSTED and can(user, doc.DOC_TYPE, "edit")


def can_remove(doc, user):
    """Anything past Draft may be deleted by someone holding the delete right.
    (A draft is deleted the ordinary way, under the tab's own Delete right.)"""
    return doc.status != W.DRAFT and can(user, doc.DOC_TYPE, "delete")


def _clean_reason(reason, what):
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError(f"Give a reason for {what}.")
    return reason[:255]


def describe(doc):
    """The document's own values as readable lines, for the log."""
    lines = []
    for f in doc._meta.concrete_fields:
        if f.name in ("id", "created_at", "modified_at", "created_by", "modified_by") or f.name.endswith(
                ("_by", "_at")):
            continue
        value = getattr(doc, f"get_{f.name}_display")() if f.choices else getattr(doc, f.name, None)
        if value not in (None, ""):
            lines.append(f"{f.verbose_name.capitalize()}: {value}")
    rel = getattr(doc, "lines", None)
    if rel is not None and hasattr(rel, "all"):
        lines += [f"Line: {line}" for line in rel.all()]
    return "\n".join(lines)


@transaction.atomic
def amend(instance, user, reason, save, changes=""):
    """Correct a posted document in one transaction.

    ``instance`` carries the new values (not yet saved); ``save`` persists it and
    its children. The stored version's effects are reversed first - appending
    reversing ledger rows and stock documents - and the new values are then posted
    afresh, so every check (stock on hand, bird counts, flock open) is made against
    the corrected position. If any step is refused, nothing at all changes.
    """
    if not can(user, instance.DOC_TYPE, "edit"):
        raise PermissionDenied("You are not allowed to edit a posted document.")
    reason = _clean_reason(reason, "changing a posted document")
    old = type(instance).objects.select_for_update().get(pk=instance.pk)
    _require(old.status == W.POSTED, old, "edited in place")
    old._workflow_write = instance._workflow_write = True
    try:
        old.on_cancel(user)
        instance.status = W.POSTED
        instance.full_clean()
        save()
        instance.on_post(user)
    finally:
        old._workflow_write = instance._workflow_write = False
    LayerDocumentLog.objects.create(
        doc_type=instance.DOC_TYPE, doc_id=instance.pk, doc_no=str(instance), action=LayerDocumentLog.EDITED,
        status_before=W.POSTED, reason=reason, detail=changes, user=user)
    return instance


@transaction.atomic
def remove(doc, user, reason):
    """Delete a posted, cancelled or in-review document, reversing what it did first.

    The reversing rows stay in the bird ledger and stock trail; the log keeps the
    document's number and what it held.
    """
    if not can(user, doc.DOC_TYPE, "delete"):
        raise PermissionDenied("You are not allowed to delete this document.")
    reason = _clean_reason(reason, "deleting the document")
    doc = type(doc).objects.select_for_update().get(pk=doc.pk)
    if doc.status == W.DRAFT:
        raise ValidationError("A draft is deleted from its own screen, not through the workflow.")
    label, before, detail, doc_id = str(doc), doc.status, describe(doc), doc.pk
    doc._workflow_write = True
    try:
        if before == W.POSTED:
            doc.on_cancel(user)
        try:
            doc.delete()
        except ProtectedError:
            raise ValidationError(f"{label} is referred to by other records and cannot be deleted.")
    finally:
        doc._workflow_write = False
    LayerDocumentLog.objects.create(
        doc_type=doc.DOC_TYPE, doc_id=doc_id, doc_no=label, action=LayerDocumentLog.DELETED,
        status_before=before, reason=reason, detail=detail, user=user)
