"""Layer's only door into inventory.

Layer never edits stock. When a document is posted it creates ordinary Stock Issue
and Stock Receive documents through here, and when it is cancelled it undoes them
with the opposite ordinary document. Every one carries a ``LayerStockLink`` row, so
the trail from a flock's feed, eggs or packing material to the inventory document
is never lost.

Because these are normal inventory documents, every existing stock report, the
negative-stock check, and the item's valuation method (standard, weighted average,
FIFO, LIFO) apply to Layer stock exactly as they do to everything else.
"""
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from layer.models import LayerStockLink


def _unit(item):
    return item.description or item.item_code


def _require(doc, item, warehouse, account, account_label, item_label, store_label):
    if item is None:
        raise ValidationError(
            f"No {item_label} is set. Choose one under Layer > Access & Workflow Settings.")
    if warehouse is None:
        farm = getattr(doc, "farm", None) or doc.flock.farm
        raise ValidationError(
            f"Farm {farm.name} has no {store_label} set, so stock cannot be moved. "
            "Set it on the Layer Farm master.")
    if account is None:
        raise ValidationError(
            f"No account is set for {account_label} documents. "
            "Choose one under Layer > Access & Workflow Settings.")


def _content_type(model):
    return ContentType.objects.get_for_model(model)


def _link(doc, kind, header, item, warehouse, quantity, rate, amount, reverses=None):
    return LayerStockLink.objects.create(
        source_content_type=_content_type(type(doc)), source_object_id=doc.pk, kind=kind,
        stock_content_type=_content_type(type(header)), stock_object_id=header.pk, item=item,
        warehouse=warehouse, quantity=quantity, rate=rate, amount=amount, reverses=reverses)


def _remark(doc, text=""):
    ctx = ""
    if getattr(doc, "flock_id", None):
        ctx = f": {doc.flock.name} / {doc.shed.name}"
    elif getattr(doc, "farm_id", None):
        ctx = f": {doc.farm.name}"
    return f"Layer {doc.number_label}{ctx}{text}"[:255]


def available(item_id, warehouse_id, on_date):
    """What may be issued on ``on_date``: no more than the store held that day, nor than it holds now."""
    from inventory.models import warehouse_item_stock

    return min(warehouse_item_stock(item_id, warehouse_id, as_of_date=on_date),
               warehouse_item_stock(item_id, warehouse_id))


def available_to(doc, item_id, warehouse_id, on_date):
    """What posting ``doc`` would find: as :func:`available`, counting back what the entry itself has taken
    and not yet had reversed, because saving a correction reverses that first."""
    from inventory.models import warehouse_item_stock

    held_then = warehouse_item_stock(item_id, warehouse_id, as_of_date=on_date)
    held_now = warehouse_item_stock(item_id, warehouse_id)
    if doc.pk:
        for link in doc.stock_links().filter(kind=LayerStockLink.ISSUE, item_id=item_id,
                                             warehouse_id=warehouse_id):
            if not link.reversals.exists():
                held_now += link.quantity
                if link.stock_document.date <= on_date:
                    held_then += link.quantity
    return min(held_then, held_now)


def issue(doc, item, quantity, warehouse, account, account_label, user, item_label="item",
          store_label="feed store"):
    """Issue ``quantity`` of ``item`` out of ``warehouse`` for ``doc``.

    Raises ``ValidationError`` - and writes nothing - when the item, store or account
    is missing, or the store does not hold enough. Runs inside the workflow's
    transaction, so a failure leaves no half-written stock document. Returns the link.
    """
    from inventory.models import StockIssue, StockIssueItem, Warehouse
    from inventory.services.valuation import compute_issue_rate

    _require(doc, item, warehouse, account, account_label, item_label, store_label)
    quantity = Decimal(str(quantity))
    # Serialise issues against one warehouse: two postings cannot both pass the
    # check below against the same stock.
    Warehouse.objects.select_for_update().get(pk=warehouse.pk)

    held = available(item.pk, warehouse.pk, doc.date)
    if quantity > held:
        raise ValidationError(
            f"Not enough stock: only {held} of {_unit(item)} available at {warehouse} "
            f"as of {doc.date:%d-%b-%Y} - cannot issue {quantity}.")

    rate = compute_issue_rate(item, warehouse.pk, doc.date, quantity)
    header = StockIssue.objects.create(date=doc.date, chart_of_account=account, created_by=user)
    line = StockIssueItem.objects.create(
        issue=header, item=item, quantity=quantity, rate=rate, location_type="warehouse",
        warehouse=warehouse, remarks=_remark(doc))
    return _link(doc, LayerStockLink.ISSUE, header, item, warehouse, quantity, line.rate, line.amount)


def receive(doc, item, quantity, warehouse, account, account_label, item_label, user, rate=None,
            store_label="egg store"):
    """Receive ``quantity`` of ``item`` into ``warehouse`` for ``doc``, at ``rate``
    (default: the item's standard cost). Returns the link."""
    from inventory.models import StockReceive, StockReceiveItem

    _require(doc, item, warehouse, account, account_label, item_label or "item", store_label)
    quantity = Decimal(str(quantity))
    rate = Decimal(str(item.standard_cost_per_unit if rate is None else rate))
    header = StockReceive.objects.create(date=doc.date, chart_of_account=account, created_by=user)
    line = StockReceiveItem.objects.create(
        receive=header, item=item, quantity=quantity, rate=rate, location_type="warehouse",
        warehouse=warehouse, remarks=_remark(doc))
    return _link(doc, LayerStockLink.RECEIPT, header, item, warehouse, quantity, line.rate, line.amount)


def reverse(doc, user):
    """Undo everything ``doc`` moved, newest first, with the opposite ordinary document.

    Nothing is deleted: each original stays, and a reversal link points at it. A
    receive is undone by a Stock Issue, so that needs the stock to still be there -
    if the eggs have since been packed away or used, it is refused and nothing at all
    is reversed. Safe to call when nothing was moved.
    """
    from inventory.models import (StockIssue, StockIssueItem, StockReceive, StockReceiveItem,
                                  Warehouse, warehouse_item_stock)

    originals = [l for l in doc.stock_links().filter(kind__in=[LayerStockLink.ISSUE, LayerStockLink.RECEIPT])
                 if not l.reversals.exists()]
    for link in reversed(originals):
        header = link.stock_document
        if link.kind == LayerStockLink.ISSUE:                       # put the stock back
            receive_header = StockReceive.objects.create(date=doc.date, chart_of_account=header.chart_of_account,
                                                         created_by=user)
            line = StockReceiveItem.objects.create(
                receive=receive_header, item=link.item, quantity=link.quantity, rate=link.rate,
                location_type="warehouse", warehouse=link.warehouse,
                remarks=_remark(doc, f" - reversal of {header.trnum}"))
            _link(doc, LayerStockLink.REVERSAL, receive_header, link.item, link.warehouse, link.quantity,
                  link.rate, line.amount, reverses=link)
        else:                                                       # take the stock back out
            Warehouse.objects.select_for_update().get(pk=link.warehouse_id)
            held = min(warehouse_item_stock(link.item_id, link.warehouse_id, as_of_date=doc.date),
                       warehouse_item_stock(link.item_id, link.warehouse_id))
            if link.quantity > held:
                raise ValidationError(
                    f"Cannot cancel: {link.quantity:,.0f} of {_unit(link.item)} came into {link.warehouse}, "
                    f"but only {held:,.0f} is left - the rest has already been used or moved on.")
            issue_header = StockIssue.objects.create(date=doc.date, chart_of_account=header.chart_of_account,
                                                     created_by=user)
            line = StockIssueItem.objects.create(
                issue=issue_header, item=link.item, quantity=link.quantity, rate=link.rate,
                location_type="warehouse", warehouse=link.warehouse,
                remarks=_remark(doc, f" - reversal of {header.trnum}"))
            _link(doc, LayerStockLink.REVERSAL, issue_header, link.item, link.warehouse, link.quantity,
                  link.rate, line.amount, reverses=link)
