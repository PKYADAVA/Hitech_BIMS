"""Duplicate-entry alerts for the Add pages.

One endpoint, ``/duplicate-check/<key>/``, answers "is what is being typed
already on the books?" for every entry screen. Each screen sends the few
fields that say what an entry *is* (the date, the farm, the item, the party,
the quantity...) and gets back the records that already carry them. The page
shows those under the row, and asks before saving over them.

Why one endpoint and not one per screen: what makes two entries "the same" is
a short, explicit list per document type, and keeping that list in one file
lets someone read it and say whether it is right. A rule here is the whole
definition of a duplicate for that screen; nothing is guessed from the form.

The check is advisory. It never blocks a save, because two identical entries
are sometimes real (two loads of the same feed on one day), and a screen that
refuses them is worked around rather than obeyed.
"""
from datetime import datetime
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_GET

MAX_MATCHES = 5


# -- reading the query string ------------------------------------------------

def _int(raw):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _date(raw):
    try:
        return datetime.strptime(str(raw).strip(), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None


def _dec(raw):
    try:
        text = str(raw).strip()
        return Decimal(text) if text else None
    except (InvalidOperation, ValueError):
        return None


def _dotted(obj, path):
    for part in path.split("."):
        obj = getattr(obj, part, None)
        if obj is None:
            return ""
    return obj


def _date_of(obj):
    return getattr(obj, "date", None) or getattr(getattr(obj, "payment", None), "date", None)


# Line models belong to a document, so editing the document excludes its lines.
EXCLUDE_FIELD = {
    "purchase.SupplierPaymentLine": "payment_id",
    "hr.EmployeePaymentLine": "payment_id",
    "broiler.FarmerGCPaymentLine": "payment_id",
}


def _exclude(qs, exclude):
    return qs.exclude(**{EXCLUDE_FIELD.get(qs.model._meta.label, "pk"): exclude})


def _fmt(d):
    return d.strftime("%d-%m-%Y") if d else ""


def _num(value):
    """12.00 -> 12, 12.50 -> 12.5: the way a person would say the quantity."""
    if value is None:
        return ""
    value = Decimal(value)
    text = f"{value:f}"
    return text.rstrip("0").rstrip(".") if "." in text else text


class Q:
    """The request's parameters, parsed once, tolerant of blanks."""

    def __init__(self, get):
        self.get = get

    def i(self, name):
        return _int(self.get.get(name))

    def d(self, name):
        return _date(self.get.get(name))

    def n(self, name):
        return _dec(self.get.get(name))

    def s(self, name):
        return (self.get.get(name) or "").strip()


# -- the rules ----------------------------------------------------------------
# Each rule returns (queryset, describe) or None when the form has not yet said
# enough to ask the question (no date, no farm...). Asking with half an answer
# would flag every entry on the farm as a twin.

def _daily_entry(q):
    from broiler.models import DailyEntry
    date, farm = q.d("date"), q.i("farm")
    if not (date and farm):
        return None
    qs = DailyEntry.objects.filter(date=date, farm_id=farm).select_related("farm")
    if q.i("batch"):
        qs = qs.filter(batch_id=q.i("batch"))

    def describe(e):
        feed = (e.feed_1_qty or 0) + (e.feed_2_qty or 0)
        return (f"{e.entry_no} · {e.farm.farm_name} · age {e.age_days} · "
                f"mortality {e.mortality}, culls {e.culls}, feed {_num(feed)} kg")
    return qs, describe, "daily_entry_list"


def _medicine_entry(q):
    from broiler.models import MedicineVaccineEntry
    date, farm, item = q.d("date"), q.i("farm"), q.i("item")
    if not (date and farm and item):
        return None
    qs = (MedicineVaccineEntry.objects.filter(date=date, farm_id=farm, item_id=item)
          .select_related("farm", "item"))
    if q.i("batch"):
        qs = qs.filter(batch_id=q.i("batch"))

    def describe(e):
        return (f"{e.entry_no} · {e.farm.farm_name} · "
                f"{e.item.description} · qty {_num(e.qty)}")
    return qs, describe, "medicine_entry_list"


def _bird_sale(q):
    from broiler.models import BirdSale, BroilerFarm
    date, farm = q.d("date"), q.i("farm")
    customer, farmer = q.i("customer"), q.i("farmer")
    # The phone does not carry a farmer on a farmer sale: the server reads it off the farm when it
    # saves, so the check does the same when the phone says it is a farmer sale.
    if not (customer or farmer) and farm and q.s("sale_type") == "farmer":
        farmer = BroilerFarm.objects.filter(pk=farm).values_list("farmer_id", flat=True).first()
    if not (date and farm and (customer or farmer)):
        return None
    qs = (BirdSale.objects.filter(date=date, farm_id=farm)
          .select_related("farm", "customer", "farmer"))
    qs = qs.filter(customer_id=customer) if customer else qs.filter(farmer_id=farmer)
    # Weight is what tells two liftings apart; a form that has not got one yet
    # is still being typed, so only compare it once it is there.
    weight = q.n("net_weight")
    if weight:
        qs = qs.filter(net_weight=weight)
    elif q.i("birds"):
        qs = qs.filter(birds=q.i("birds"))
    else:
        return None

    def describe(s):
        party = s.customer.name if s.customer_id else (str(s.farmer) if s.farmer_id else "")
        return (f"{s.sale_no} · {s.farm.farm_name} · {party} · "
                f"{s.birds} birds, {_num(s.net_weight)} kg")
    return qs, describe, "bird_sale_list"


def _bird_receipt(q):
    from broiler.models import BirdSaleReceipt
    date, amount = q.d("date"), q.n("amount")
    customer, farmer = q.i("customer"), q.i("farmer")
    if not (date and amount and (customer or farmer)):
        return None
    qs = (BirdSaleReceipt.objects.filter(date=date, amount=amount)
          .select_related("customer", "farmer"))
    qs = qs.filter(customer_id=customer) if customer else qs.filter(farmer_id=farmer)

    def describe(r):
        party = r.customer.name if r.customer_id else (str(r.farmer) if r.farmer_id else "")
        return f"{r.receipt_no} · {party} · Rs {_num(r.amount)} · {r.mode}"
    return qs, describe, "bird_sale_receipt_list"


def _stock_transfer(q):
    from inventory.models import StockTransfer
    date, item, qty = q.d("date"), q.i("item"), q.n("quantity")
    if not (date and item and qty):
        return None
    qs = (StockTransfer.objects.filter(date=date, item_id=item, quantity=qty)
          .select_related("item", "from_warehouse", "from_farm",
                          "to_warehouse", "to_farm"))
    # A side is only compared when the form has chosen one; leaving it out
    # widens the match rather than hiding a twin.
    for side in ("from", "to"):
        if q.i(side + "_warehouse"):
            qs = qs.filter(**{side + "_warehouse_id": q.i(side + "_warehouse")})
        elif q.i(side + "_farm"):
            qs = qs.filter(**{side + "_farm_id": q.i(side + "_farm")})
    if not (q.i("to_warehouse") or q.i("to_farm") or q.i("from_warehouse") or q.i("from_farm")):
        return None

    def place(wh, farm):
        return (wh.name if wh else None) or (farm.farm_name if farm else "") or "?"

    def describe(t):
        return (f"{t.trnum} · {t.item.description} · {_num(t.quantity)} · "
                f"{place(t.from_warehouse, t.from_farm)} to {place(t.to_warehouse, t.to_farm)}")
    return qs, describe, "stock_transfer_list"


def _chicks_placement(q):
    # A placement is a transfer into a farm, so its twin is a transfer too.
    from inventory.models import StockTransfer
    date, farm, qty = q.d("date"), q.i("to_farm"), q.n("quantity")
    if not (date and farm and qty):
        return None
    qs = (StockTransfer.objects.filter(date=date, to_farm_id=farm, quantity=qty)
          .select_related("item", "to_farm"))
    if q.i("item"):
        qs = qs.filter(item_id=q.i("item"))

    def describe(t):
        return f"{t.trnum} · {t.to_farm.farm_name} · {t.item.description} · {_num(t.quantity)}"
    return qs, describe, "chicks_placement_list"


def _transfer_like(model_path, header_no, items_related, label_list):
    """Medicine transfer: a header on a date between two places, with item lines."""
    def rule(q):
        from django.apps import apps
        model = apps.get_model(model_path)
        date, item, qty = q.d("date"), q.i("item"), q.n("quantity")
        if not (date and item and qty):
            return None
        qs = model.objects.filter(date=date, **{
            items_related + "__item_id": item, items_related + "__quantity": qty,
        }).distinct()
        for side in ("from", "to"):
            if q.i(side + "_warehouse"):
                qs = qs.filter(**{side + "_warehouse_id": q.i(side + "_warehouse")})
            elif q.i(side + "_farm"):
                qs = qs.filter(**{side + "_farm_id": q.i(side + "_farm")})

        def describe(t):
            return f"{getattr(t, header_no)} · {_num(qty)} of the same item"
        return qs, describe, label_list
    return rule


def _located_lines(model_path, items_related, list_name, place_on_header=False):
    """Stock issue / receipt carry the place on each line; an adjustment on its header."""
    def rule(q):
        from django.apps import apps
        model = apps.get_model(model_path)
        date, item, qty = q.d("date"), q.i("item"), q.n("quantity")
        if not (date and item and qty):
            return None
        lookup = {"date": date, items_related + "__item_id": item,
                  items_related + "__quantity": qty}
        place = "" if place_on_header else items_related + "__"
        if q.i("warehouse"):
            lookup[place + "warehouse_id"] = q.i("warehouse")
        elif q.i("farm"):
            lookup[place + "farm_id"] = q.i("farm")
        qs = model.objects.filter(**lookup).distinct()

        def describe(t):
            return f"{t.trnum} · {_num(qty)} of the same item"
        return qs, describe, list_name
    return rule


def _document(model_path, party, amount_field, no_attr, list_name, party_label=None):
    """A document on a date, with a party and an amount: all three alike is a repeat.

    ``party`` is both the query parameter and the model field; the amount comes
    in as ``amount``. ``no_attr`` may be dotted (a line's header number).
    """
    def rule(q):
        from django.apps import apps
        model = apps.get_model(model_path)
        date, who, amount = q.d("date"), q.i(party), q.n("amount")
        if not (date and who and amount):
            return None
        header = "payment__" if "." in no_attr else ""
        qs = model.objects.filter(**{header + "date": date, party + "_id": who,
                                     amount_field: amount})

        def describe(o):
            return f"{_dotted(o, no_attr)} · Rs {_num(amount)}, same date and {party_label or party}"
        return qs, describe, list_name
    return rule


def _numbers_only(q):
    """Documents with no amount to compare: only their typed numbers are checked."""
    return None


_DOCS = {
    "general_purchase": _document("purchase.GeneralPurchase", "supplier", "net_amount",
                                  "purchase_no", "general_purchase_list"),
    "chicks_purchase": _document("purchase.ChicksPurchase", "supplier", "net_amount",
                                 "purchase_no", "chicks_purchase_list"),
    "debit_note": _document("purchase.DebitNote", "supplier", "amount", "note_no",
                            "debit_note_list"),
    "credit_note": _document("purchase.CreditNote", "supplier", "amount", "note_no",
                             "credit_note_list"),
    "supplier_payment": _document("purchase.SupplierPaymentLine", "supplier", "amount",
                                  "payment.payment_no", "payment_list"),
    "sales_invoice": _document("sales.SalesInvoice", "customer", "net_amount",
                               "invoice_no", "sales_invoice_list"),
    "sales_receipt": _document("sales.SalesReceipt", "customer", "amount",
                               "receipt_no", "sales_receipt_list"),
    "customer_debit_note": _document("sales.CustomerDebitNote", "customer", "amount",
                                     "note_no", "customer_debit_note_list"),
    "customer_credit_note": _document("sales.CustomerCreditNote", "customer", "amount",
                                      "note_no", "customer_credit_note_list"),
    "chick_sale": _document("hatchery.ChickSale", "customer", "final_amount",
                            "bill_no", "chick_sale_list"),
    "chick_sale_receipt": _document("hatchery.ChickSaleReceipt", "customer", "amount",
                                    "receipt_no", "chick_sale_receipt_list"),
    "employee_advance": _document("hr.EmployeeAdvance", "employee", "amount",
                                  "advance_no", "employee_advance_list"),
    "employee_payment": _document("hr.EmployeePaymentLine", "employee", "amount",
                                  "payment.payment_no", "employee_payment_list"),
    "gc_payment": _document("broiler.FarmerGCPaymentLine", "farm", "amount",
                            "payment.payment_no", "farmer_gc_payment"),
    "egg_purchase": _numbers_only,
    "delivery_challan": _numbers_only,
}


RULES = {
    "daily_entry": _daily_entry,
    "medicine_entry": _medicine_entry,
    "bird_sale": _bird_sale,
    "bird_receipt": _bird_receipt,
    "stock_transfer": _stock_transfer,
    "chicks_placement": _chicks_placement,
    "medicine_transfer": _transfer_like(
        "inventory.MedicineTransfer", "trnum", "items", "medicine_transfer_list"),
    "stock_issue": _located_lines(
        "inventory.StockIssue", "items", "stock_issue_list"),
    "stock_receive": _located_lines(
        "inventory.StockReceive", "items", "stock_receive_list"),
    **_DOCS,
    "inventory_adjustment": _located_lines(
        "inventory.InventoryAdjustment", "items", "inventory_adjustment_list",
        place_on_header=True),
}


# -- typed numbers -------------------------------------------------------------
# A number somebody types by hand (Doc No, DC No, Bill No, Reference No) is the
# one thing on a document that should not repeat, so it is checked on its own
# as well as through the rule above. Each entry is
#   (param, model, field, label, number attribute, scope, list name)
# where `scope` names the fields that must match as well. A delivery challan
# legitimately covers several items and a Doc No may be shared by one party's
# liftings, so a number is only a repeat for the same item / party / supplier.
# Scope params are matched when given; if the form gave none of them the number
# is not checked (the question cannot be asked yet).
NUMBERS = {
    "bird_sale": [("doc_no", "broiler.BirdSale", "doc_no", "Doc No", "sale_no",
                   [("customer", "customer_id"), ("farmer", "farmer_id")], "bird_sale_list")],
    "bird_receipt": [("reference_no", "broiler.BirdSaleReceipt", "reference_no",
                      "Reference No", "receipt_no", [], "bird_sale_receipt_list")],
    "stock_transfer": [("dc_no", "inventory.StockTransfer", "dc_no", "DC No", "trnum",
                        [("item", "item_id")], "stock_transfer_list")],
    "chicks_placement": [("dc_no", "inventory.StockTransfer", "dc_no", "DC No", "trnum",
                          [("item", "item_id")], "chicks_placement_list")],
    "medicine_transfer": [("dc_no", "inventory.MedicineTransfer", "dc_no", "DC No", "trnum",
                           [], "medicine_transfer_list")],
    "inventory_adjustment": [("bill_no", "inventory.InventoryAdjustment", "bill_no",
                              "Bill No", "trnum", [], "inventory_adjustment_list")],

    "general_purchase": [
        ("bill_no", "purchase.GeneralPurchase", "bill_no", "Bill No", "purchase_no",
         [("supplier", "supplier_id")], "general_purchase_list"),
        ("dc_no", "purchase.GeneralPurchase", "dc_no", "DC No", "purchase_no",
         [("supplier", "supplier_id")], "general_purchase_list")],
    "chicks_purchase": [
        ("bill_no", "purchase.ChicksPurchase", "bill_no", "Bill No", "purchase_no",
         [("supplier", "supplier_id")], "chicks_purchase_list"),
        ("dc_no", "purchase.ChicksPurchase", "dc_no", "DC No", "purchase_no",
         [("supplier", "supplier_id")], "chicks_purchase_list")],
    "supplier_payment": [("reference_no", "purchase.SupplierPaymentLine", "reference_no",
                          "Reference No", "payment.payment_no", [], "payment_list")],
    "sales_invoice": [
        ("reference_no", "sales.SalesInvoice", "reference_no", "Reference No", "invoice_no",
         [("customer", "customer_id")], "sales_invoice_list"),
        ("eway_bill_no", "sales.SalesInvoice", "eway_bill_no", "E-way Bill No", "invoice_no",
         [], "sales_invoice_list")],
    "sales_receipt": [("reference_no", "sales.SalesReceipt", "reference_no", "Reference No",
                       "receipt_no", [], "sales_receipt_list")],
    "chick_sale_receipt": [("reference_no", "hatchery.ChickSaleReceipt", "reference_no",
                            "Reference No", "receipt_no", [], "chick_sale_receipt_list")],
    "egg_purchase": [("dc_no", "hatchery.EggPurchase", "dc_no", "DC No", "transaction_no",
                      [("supplier", "supplier_id")], "egg_purchase_list")],
    "delivery_challan": [
        ("transport_document_no", "hatchery.DeliveryChallan", "transport_document_no",
         "Transport Document No", "challan_no", [], "delivery_challan_list"),
        ("eway_bill_no", "hatchery.DeliveryChallan", "eway_bill_no", "E-way Bill No",
         "challan_no", [], "delivery_challan_list")],
    "employee_advance": [("reference_no", "hr.EmployeeAdvance", "reference_no", "Reference No",
                          "advance_no", [], "employee_advance_list")],
    "employee_payment": [("reference_no", "hr.EmployeePaymentLine", "reference_no",
                          "Reference No", "payment.payment_no", [], "employee_payment_list")],
    "gc_payment": [("reference_no", "broiler.FarmerGCPaymentLine", "reference_no",
                    "Reference No", "payment.payment_no", [], "farmer_gc_payment")],
}


def _number_matches(key, q, exclude):
    from django.apps import apps
    out = []
    for param, model_path, field, label, no_attr, scope, list_name in NUMBERS.get(key, []):
        value = q.s(param)
        if not value:
            continue
        lookup = {field + "__iexact": value}
        if scope:
            given = [(p, f) for p, f in scope if q.i(p)]
            if not given:
                continue
            for p, f in given:
                lookup[f] = q.i(p)
        qs = apps.get_model(model_path).objects.filter(**lookup)
        if exclude:
            qs = _exclude(qs, exclude)
        try:
            url = reverse(list_name)
        except NoReverseMatch:
            url = ""
        for obj in qs.order_by("-pk")[:MAX_MATCHES]:
            out.append({"id": obj.pk, "date": _fmt(_date_of(obj)),
                        "text": f"{label} {value} is already used on {_dotted(obj, no_attr)}",
                        "url": url, "number": True})
    return out


def find_duplicates(key, get, exclude=None):
    """Matches for ``key`` given query parameters ``get``. [] if none or unknown."""
    rule = RULES.get(key)
    if rule is None:
        return []
    q = Q(get)
    out = []
    built = rule(q)
    if built is not None:
        qs, describe, list_name = built
        if exclude:
            qs = _exclude(qs, exclude)
        try:
            url = reverse(list_name)
        except NoReverseMatch:
            url = ""
        out = [{"id": obj.pk, "date": _fmt(_date_of(obj)),
                "text": describe(obj), "url": url}
               for obj in qs.order_by("-pk")[:MAX_MATCHES]]
    # A number match on the very record the rule already found adds nothing.
    seen = {(m["id"], m["url"]) for m in out}
    out += [m for m in _number_matches(key, q, exclude) if (m["id"], m["url"]) not in seen]
    return out


@login_required
@require_GET
def duplicate_check(request, key):
    if key not in RULES:
        return JsonResponse({"error": "Unknown entry type."}, status=404)
    return JsonResponse({"matches": find_duplicates(
        key, request.GET, exclude=_int(request.GET.get("exclude")))})
