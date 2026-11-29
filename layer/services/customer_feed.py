"""Layer's contribution to the shared Sales customer screens.

Customer Outstanding, the customer statement, the aged balances and the "balance so far"
shown on receipt forms all add up each module's sales and receipts separately. Rather than
teach every one of those places how a Layer egg sale, return or receipt is built, they ask
here for one flat list of events and add it in alongside the hatchery and broiler ones.

Only posted documents count (a draft or cancelled one owes nothing), and the amounts are
what the customer owes: tax and billed freight included, returns as credits.

Each event is an ``Event``: ``debit`` raises what the customer owes (a sale), ``credit``
lowers it (a return or a receipt).
"""
from collections import namedtuple
from decimal import Decimal

from layer import formats
from layer.models import (LayerBirdSale, LayerCustomerReceipt, LayerEggSale, LayerEggSaleReturn,
                          WorkflowDocument)

POSTED = WorkflowDocument.POSTED

Event = namedtuple("Event", "customer_id date kind doc_type number label amount birds remarks")
DEBIT, CREDIT = "debit", "credit"


def events(customer_ids=None, customer=None):
    """Every posted Layer event for the given customers, oldest first.

    Pass ``customer`` for one, or ``customer_ids`` for many. Returns a list of ``Event``.
    """
    if customer is not None:
        customer_ids = [customer.pk]
    ids = list(customer_ids) if customer_ids is not None else None

    def only(qs, field="customer_id"):
        return qs if ids is None else qs.filter(**{f"{field}__in": ids})

    out = []
    for o in only(LayerEggSale.objects.filter(status=POSTED)):
        out.append(Event(o.customer_id, o.date, DEBIT, "Egg Sale", o.sale_no,
                         f"{formats.number(o.total_eggs)} eggs", o.total_amount, 0, o.remarks))
    for o in only(LayerBirdSale.objects.filter(status=POSTED)):
        out.append(Event(o.customer_id, o.date, DEBIT, "Spent Hen Sale", o.sale_no,
                         f"{formats.number(o.birds)} spent hens", o.total_amount, o.birds, o.remarks))
    for o in only(LayerEggSaleReturn.objects.filter(status=POSTED).select_related("sale"), "sale__customer_id"):
        out.append(Event(o.sale.customer_id, o.date, CREDIT, "Egg Sale Return", o.return_no,
                         f"returned against {o.sale.sale_no}", o.total_amount, 0, o.remarks))
    for o in only(LayerCustomerReceipt.objects.filter(status=POSTED)):
        out.append(Event(o.customer_id, o.date, CREDIT, "Layer Receipt", o.receipt_no,
                         f"{o.mode} receipt", o.amount, 0, o.remarks))
    out.sort(key=lambda e: (e.date, e.number))
    return out


def signed(event):
    """The event's effect on the balance: positive owed to us, negative owed by us."""
    return Decimal(event.amount) if event.kind == DEBIT else -Decimal(event.amount)


def net_balance(customer, before=None, upto=None, exclude_receipt_id=None):
    """What Layer documents alone leave the customer owing, optionally within dates."""
    total = Decimal("0")
    for e in events(customer=customer):
        if before is not None and e.date >= before:
            continue
        if upto is not None and e.date > upto:
            continue
        total += signed(e)
    if exclude_receipt_id:
        gone = LayerCustomerReceipt.objects.filter(pk=exclude_receipt_id, status=POSTED, customer=customer).first()
        if gone:
            total += Decimal(gone.amount)
    return total
