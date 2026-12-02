"""What Layer's setup pages can say about themselves: which settings are filled in, which are still needed, and
who can take each approval step. Advice for the person setting Layer up. Nothing here saves or changes anything,
and a mark is never a rule: what is refused and when is decided where the posting happens.

A mark is ``{"text", "tone"}``: tone ``success`` (set), ``danger`` (needed and missing) or ``secondary`` (not
needed yet, or needed only for some entries).
"""
from collections import defaultdict

SET = {"text": "Set", "tone": "success"}


def _mark(value, needed, why_not_needed):
    """``value`` is the chosen account or item (or ``None``). ``needed`` says whether it is needed now. An account
    that is empty and not needed gets the reason in grey, or no mark at all when the reason is blank (the page's
    OFF banner already says it)."""
    if value:
        return dict(SET)
    if needed:
        return {"text": "Needed - not set", "tone": "danger"}
    return {"text": f"Not set - {why_not_needed}", "tone": "secondary"} if why_not_needed else None


def stock_marks(settings):
    """Marks for the Stock and Egg Accounts page. Feed, medicine, ungraded egg item and egg account are needed
    before a feed, health or egg entry can be posted; the packing account only when packing uses material."""
    marks = {name: _mark(getattr(settings, f"{name}_id"), True, "")
             for name in ("feed_account", "medicine_account", "ungraded_egg_item", "egg_account")}
    marks["packing_account"] = _mark(settings.packing_account_id, False, "needed only when packing uses material")
    return marks


def stock_summary(marks):
    """``{"missing": [names], "ready": bool}`` for the strip at the top of the page."""
    names = {"feed_account": "feed issues", "medicine_account": "vaccine and medicine issues",
             "ungraded_egg_item": "ungraded egg item", "egg_account": "egg receipts and issues"}
    missing = [label for key, label in names.items() if marks[key]["tone"] == "danger"]
    return {"missing": missing, "ready": not missing}


SALES_NEEDED = ("egg_sales_account", "bird_sales_account", "returns_account", "expense_credit_account")
SALES_SOMETIMES = {"tax_account": "needed only for sales that charge tax",
                   "freight_account": "needed only for sales that bill freight"}
COST_NEEDED = ("chick_cost_account", "feed_cost_account", "feed_stock_account", "medicine_cost_account",
               "medicine_stock_account")


def posting_marks(posting):
    """Marks for the Ledger Posting page. An account is called needed only while the switch it belongs to is on;
    with the switch off a missing account is not a fault, and is not marked at all."""
    marks = {}
    for name in SALES_NEEDED:
        marks[name] = _mark(getattr(posting, f"{name}_id"), posting.enabled, "")
    for name, why in SALES_SOMETIMES.items():
        marks[name] = _mark(getattr(posting, f"{name}_id"), False, why)
    for name in COST_NEEDED:
        marks[name] = _mark(getattr(posting, f"{name}_id"), posting.post_costs, "")
    # Blank is a choice here: the supplier's own ledger is credited.
    marks["chick_credit_account"] = ({"text": "Set", "tone": "success"} if posting.chick_credit_account_id else
                                     {"text": "Blank - the supplier's own ledger is credited", "tone": "secondary"})
    return marks


def posting_state(posting, marks):
    """The two switches, in words, and what is still missing under each one that is on."""
    def missing(names):
        return [n for n in names if marks[n] and marks[n]["tone"] == "danger"]

    return {"sales": {"on": posting.enabled, "cutoff": posting.cutoff_date,
                      "missing": missing(SALES_NEEDED) if posting.enabled else []},
            "costs": {"on": posting.post_costs, "cutoff": posting.costs_cutoff_date,
                      "missing": missing(COST_NEEDED) if posting.post_costs else []}}


def step_takers(workflow_permissions, admin_group_ids=()):
    """Who can take each approval step, per document type: ``{doc: {"verify": [group names], "approve": [...]}}``.
    ``workflow_permissions`` are the LayerWorkflowPermission rows. Administrator groups can always take every
    step, so they are not listed group by group."""
    out = defaultdict(lambda: {"verify": [], "approve": []})
    for row in workflow_permissions:
        if row.group_id in admin_group_ids:
            continue
        if row.can_verify:
            out[row.doc_type]["verify"].append(row.group.name)
        if row.can_approve:
            out[row.doc_type]["approve"].append(row.group.name)
    for steps in out.values():
        for names in steps.values():
            names.sort(key=str.lower)
    return out
