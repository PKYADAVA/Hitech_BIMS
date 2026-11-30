"""The totals cards above an entry register.

They cover every entry the filters match, not only the rows the page was sent, and only entries of one status:
the one chosen in the filter, or Posted when none is chosen, so that drafts and cancelled entries never swell a
total. Each figure is a database sum of what the entries and their lines store.
"""
from django.db.models import Sum

from layer import formats
from layer.models import LayerEggCollection, LayerEggGradingLine, LayerEggTransferLine, WorkflowDocument

#: The status filter's extra choice: entries that wait for somebody's next step.
AWAITING = "awaiting"
AWAITING_STATUSES = (WorkflowDocument.SUBMITTED, WorkflowDocument.VERIFIED, WorkflowDocument.APPROVED)


def _sum(entries, *fields):
    """The stored fields added up over the entries (0 when there are none)."""
    found = entries.aggregate(**{f"s{i}": Sum(field) for i, field in enumerate(fields)})
    return sum(found[key] or 0 for key in found)


def _field(label, field, shown=formats.number):
    return lambda entries: (label, shown(_sum(entries, field)))


def _money(label, field):
    return _field(label, field, formats.money)


def _lines(label, model, parent, *more):
    """Eggs on the entries' lines, plus any ``more`` fields kept on the entry itself. Added up apart from the
    entries' own fields: joined in one query, those would be counted once for every line."""
    def card(entries):
        on_lines = _sum(model.objects.filter(**{f"{parent}__in": entries.values("pk")}), "quantity")
        return label, formats.number(on_lines + (_sum(entries, *more) if more else 0))
    return card


#: record type -> its cards after the number of entries. A record type with nothing meaningful to add up (an
#: average of averages, counts in different units) shows the number of entries alone.
CARDS = {
    "chick_receipt": (_field("Chargeable birds", "qty_received"), _field("Free birds", "free_qty"),
                      _money("Amount", "amount")),
    "placement": (_field("Birds placed", "quantity"),),
    "daily_record": (_field("Dead", "mortality"), _field("Culled", "culls")),
    "feed_consumption": (_field("Feed (kg)", "quantity_kg"),),
    "egg_collection": (
        lambda e: ("Eggs laid", formats.number(_sum(e, *LayerEggCollection.GRADEABLE, *LayerEggCollection.WASTAGE))),
        lambda e: ("For grading", formats.number(_sum(e, *LayerEggCollection.GRADEABLE))),
        lambda e: ("Wasted", formats.number(_sum(e, *LayerEggCollection.WASTAGE)))),
    "egg_grading": (_field("Ungraded eggs used", "ungraded_used"),
                    _lines("Graded", LayerEggGradingLine, "grading"), _field("Wasted", "wastage")),
    "egg_packing": (_field("Eggs packed", "eggs"),),
    "egg_sale": (_field("Eggs", "total_eggs"), _money("Before tax", "taxable_amount"),
                 _money("Amount", "total_amount")),
    "egg_sale_return": (_money("Tax credited", "tax_amount"), _money("Credit amount", "total_amount")),
    "customer_receipt": (_money("Amount", "amount"),),
    "bird_sale": (_field("Birds sold", "birds"), _money("Amount", "total_amount")),
    "flock_expense": (_money("Amount", "amount"),),
    "bird_transfer": (_field("Birds moved", "quantity"), _field("Died on the way", "dead_in_transit")),
    "egg_transfer": (_lines("Eggs moved", LayerEggTransferLine, "transfer", "ungraded_qty"),),
    "sales_order": (_field("Eggs ordered", "total_eggs"), _money("Value before tax", "total_amount")),
    "egg_dispatch": (_field("Eggs dispatched", "total_eggs"),),
}


def totals(key, model, matching, status):
    """``matching``: the register's rows after its filters. Returns ``{"status": "Posted", "cards": [...]}``."""
    names = dict(WorkflowDocument.STATUSES)
    if status == AWAITING:
        name, counted = "Awaiting action", AWAITING_STATUSES
    else:
        chosen = status if status in names else WorkflowDocument.POSTED
        name, counted = names[chosen], (chosen,)
    # by primary key alone: a scope or search that joins other tables must not count an entry twice
    entries = model.objects.filter(pk__in=matching.filter(status__in=counted).values("pk"))
    cards = [("Entries", formats.number(entries.count()))] + [card(entries) for card in CARDS.get(key, ())]
    return {"status": name, "cards": cards}
