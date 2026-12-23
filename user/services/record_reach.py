"""Whether a record named by its number is within a user's limits.

Lists and pickers were narrowed by the Data Scope; the address that opens, edits
or deletes one record by its number mostly was not, so anyone with the screen's
rights could reach another branch's record by typing its number.

The rule:

* **View** when any limited place on the record is yours.
* **Change or delete** only when every limited place on it is yours.
* Only kinds of limit you actually have are counted -- with a farm limit and no
  warehouse limit, a transfer's warehouse says nothing either way.
* A record tied to no place is not refused here.

A place is a farm, a warehouse or a branch; a batch counts as its farm. Which
records and which addresses are held to this is written out in ``RECORDS``: an
address not listed there is **not** protected by this module.
"""
from django.apps import apps
from django.db.models import Exists, OuterRef, Q

#: model -> the child rows that also name places, and the addresses whose
#: ``<int:...>`` argument is that record's number.
RECORDS = {
    # ---- stock ---------------------------------------------------------------
    "inventory.StockTransfer": {"urls": [
        ("stock_transfer_api", "id"), ("stock_transfer_attachments", "id"),
        ("stock_transfer_transaction_history", "pk")]},
    "inventory.MedicineTransfer": {"urls": [
        ("medicine_transfer_api", "id"), ("medicine_transfer_attachments", "id")]},
    "inventory.InventoryAdjustment": {"urls": [
        ("inventory_adjustment_api", "id"), ("inventory_adjustment_attachments", "id")]},
    "inventory.StockIssue": {"lines": ["items"], "urls": [
        ("stock_issue_api", "id"), ("stock_issue_attachments", "id")]},
    "inventory.StockReceive": {"lines": ["items"], "urls": [
        ("stock_receive_api", "id"), ("stock_receive_attachments", "id")]},
    # ---- broiler transactions ------------------------------------------------
    "broiler.DailyEntry": {"urls": [
        ("daily_entry_api", "id"), ("daily_entry_attachments", "id"),
        ("daily_entry_edit", "id"), ("daily_entry_request_change", "id"),
        ("daily_entry_single_edit", "id"), ("daily_entry_single_request_change", "id")]},
    "broiler.MedicineVaccineEntry": {"urls": [
        ("medicine_entry_api", "id"), ("medicine_entry_attachments", "id")]},
    "broiler.BirdSale": {"urls": [
        ("bird_sale_api", "id"), ("bird_sale_photos", "id"), ("bird_sale_edit", "id"),
        ("bird_sale_request_change", "id")]},
    "broiler.BirdSaleReceipt": {"urls": [
        ("bird_sale_receipt_api", "id"), ("bird_sale_receipt_attachments", "id"),
        ("bird_sale_receipt_edit", "id"), ("bird_sale_receipt_request_change", "id")]},
    "broiler.BroilerDisease": {"urls": [
        ("broiler_disease_detail", "id"), ("broiler_disease_delete", "id")]},
    "broiler.FarmLocationCapture": {"urls": [
        ("farm_location_capture_edit", "id"), ("farm_location_capture_delete", "id"),
        ("farm_location_capture_clear", "id"), ("farm_location_capture_complete", "id"),
        ("farm_location_capture_request_change", "id")]},
    "broiler.FarmerFarmSetupRequest": {"urls": [
        ("farmer_farm_setup_request_api_detail", "id"),
        ("farmer_farm_setup_request_edit", "id"),
        ("farmer_farm_setup_request_approve", "id"),
        ("farmer_farm_setup_request_reject", "id"),
        ("farmer_farm_setup_request_attachments", "id"),
        ("farmer_farm_setup_request_clear_location", "id")]},
    "broiler.FarmerGCPayment": {"lines": ["lines"], "urls": [
        ("farmer_gc_payment_edit", "id"), ("farmer_gc_payment_delete", "id"),
        ("farmer_gc_payment_attachments", "id")]},
    "broiler.GrowingChargeSettlement": {"urls": [
        ("gc_settlement_detail", "id"), ("gc_settlement_delete", "id"),
        ("gc_settlement_print", "id"), ("gc_settlement_recalculate", "id"),
        ("gc_settlement_toggle_lock", "id"), ("gc_settlement_attachments", "id")]},
    "broiler.GrowingChargeScheme": {"urls": [
        ("growing_charge_edit", "id"), ("growing_charge_delete", "id"),
        ("growing_charge_duplicate", "id"), ("growing_charge_toggle_active", "id"),
        ("growing_charge_toggle_lock", "id"),
        ("gc_realization_medicine_cost_save", "scheme_id")]},
    "broiler.FarmRoute": {"lines": ["stops"], "urls": [
        ("route_detail", "route_id"), ("route_duplicate", "route_id"),
        ("route_recalculate", "route_id"), ("route_update", "route_id"),
        ("route_delete", "route_id")]},
    # ---- the places themselves, and what hangs on them -------------------------
    "broiler.Branch": {"urls": [
        ("branch_edit", "id"), ("branch_delete", "id"),
        ("branch_toggle_active", "id"), ("branch_toggle_lock", "id")]},
    "broiler.BroilerFarm": {"urls": [
        ("broiler_farm_detail", "id"), ("broiler_farm_update", "id"),
        ("broiler_farm_delete", "id"), ("farm_open_batches", "farm_id"),
        ("broiler_batch_next_name", "farm_id")]},
    "broiler.BroilerBatch": {"urls": [
        ("broiler_batch_edit", "id"), ("broiler_batch_delete", "id"),
        ("batch_shed_headroom", "batch_id")]},
    "broiler.BroilerFarmShed": {"urls": [
        ("broiler_farm_shed_detail", "id"), ("broiler_farm_shed_delete", "id")]},
    "broiler.BroilerLine": {"urls": [
        ("broiler_line_edit", "id"), ("broiler_line_delete", "id"),
        ("broiler_line_toggle_active", "id"), ("broiler_line_toggle_lock", "id")]},
    "broiler.Supervisor": {"urls": [
        ("supervisor_edit", "id"), ("supervisor_delete", "id")]},
    "inventory.Warehouse": {"urls": [
        ("warehouse_update", "id"), ("warehouse_delete", "id")]},
    # ---- hatchery ------------------------------------------------------------
    "hatchery.EggPurchase": {"urls": [
        ("egg_purchase_api_detail", "id"), ("egg_purchase_attachments", "id"),
        ("egg_purchase_edit", "id"), ("egg_purchase_request_change", "id")]},
    "hatchery.EggGrading": {"urls": [
        ("egg_grading_api_detail", "id"), ("egg_grading_attachments", "id"),
        ("egg_grading_edit", "id"), ("egg_grading_request_change", "id")]},
    "hatchery.DeliveryChallan": {"urls": [
        ("delivery_challan_api_detail", "id"), ("delivery_challan_attachments", "id"),
        ("delivery_challan_edit", "id"), ("delivery_challan_request_change", "id")]},
    "hatchery.ChickSale": {"urls": [
        ("chick_sale_api_detail", "id"), ("chick_sale_attachments", "id"),
        ("chick_sale_edit", "id"), ("chick_sale_request_change", "id")]},
    "hatchery.ChickSaleReceipt": {"urls": [
        ("chick_sale_receipt_api", "id"), ("chick_sale_receipt_attachments", "id"),
        ("chick_sale_receipt_edit", "id"), ("chick_sale_receipt_request_change", "id")]},
    # ---- purchase and sales --------------------------------------------------
    "purchase.GeneralPurchase": {"lines": ["items"], "urls": [
        ("general_purchase_edit", "id"), ("general_purchase_delete", "id"),
        ("general_purchase_attachments", "id"), ("general_purchase_request_change", "id")]},
    "purchase.ChicksPurchase": {"lines": ["items"], "urls": [
        ("chicks_purchase_edit", "id"), ("chicks_purchase_delete", "id"),
        ("chicks_purchase_attachments", "id"), ("chicks_purchase_request_change", "id")]},
    "purchase.SupplierPayment": {"urls": [
        ("payment_edit", "id"), ("payment_delete", "id"), ("payment_attachments", "id"),
        ("payment_request_change", "id")]},
    "purchase.DebitNote": {"urls": [
        ("debit_note_edit", "id"), ("debit_note_delete", "id"),
        ("debit_note_attachments", "id"), ("debit_note_request_change", "id")]},
    "purchase.CreditNote": {"urls": [
        ("credit_note_edit", "id"), ("credit_note_delete", "id"),
        ("credit_note_attachments", "id"), ("credit_note_request_change", "id")]},
    "sales.SalesInvoice": {"urls": [
        ("sales_invoice_edit", "id"), ("sales_invoice_delete", "id"),
        ("sales_invoice_attachments", "id"), ("sales_invoice_request_change", "id")]},
    "sales.SalesReceipt": {"urls": [
        ("sales_receipt_api", "id"), ("sales_receipt_attachments", "id"),
        ("sales_receipt_edit", "id"), ("sales_receipt_request_change", "id")]},
    "sales.CustomerDebitNote": {"urls": [
        ("customer_debit_note_edit", "id"), ("customer_debit_note_delete", "id"),
        ("customer_debit_note_attachments", "id"),
        ("customer_debit_note_request_change", "id")]},
    "sales.CustomerCreditNote": {"urls": [
        ("customer_credit_note_edit", "id"), ("customer_credit_note_delete", "id"),
        ("customer_credit_note_attachments", "id"),
        ("customer_credit_note_request_change", "id")]},
    # ---- account -------------------------------------------------------------
    "account.PettyExpense": {"urls": [
        ("petty_expense_edit", "id"), ("api_petty_expense_save", "id"),
        ("api_petty_expense_post", "id"), ("api_petty_expense_cancel", "id"),
        ("api_petty_expense_delete", "id"), ("api_petty_expense_attach", "id"),
        ("petty_expense_transaction_history", "id")]},
    "account.Voucher": {"urls": [
        ("api_voucher_detail", "id"), ("api_voucher_post", "id"),
        ("api_voucher_cancel", "id"), ("api_voucher_attach", "id"),
        ("voucher_transaction_history", "id")]},
    # ---- HR money; the staff records themselves are not on this list ---------
    "hr.EmployeePayment": {"urls": [
        ("employee_payment_edit", "id"), ("employee_payment_delete", "id")]},
    "hr.EmployeeAdvance": {"urls": [
        ("employee_advance_edit", "id"), ("employee_advance_delete", "id")]},
}

#: ``url name -> (model label, url argument, child accessors)``.
BY_URL = {
    url_name: (label, kwarg, tuple(entry.get("lines", ())))
    for label, entry in RECORDS.items()
    for url_name, kwarg in entry["urls"]
}

#: A related model that *is* a kind of place, and the kind it is.
_KIND = {"broiler.BroilerFarm": "farm", "broiler.BroilerBatch": "batch",
         "broiler.Branch": "branch", "inventory.Warehouse": "warehouse"}


def _farm_of_batch(batch_id):
    from broiler.models import BroilerBatch

    return (BroilerBatch.objects.filter(pk=batch_id)
            .values_list("broiler_farm_id", flat=True).first())


def _place(kind, pk, farm_of=None):
    if kind != "batch":
        return (kind, pk)
    farm = _farm_of_batch(pk) if farm_of is None else farm_of.get(pk)
    return ("farm", farm) if farm else None


def _own_places(record, farm_of=None):
    found = set()
    for field in record._meta.fields:
        if not field.is_relation:
            continue
        kind = _KIND.get(field.related_model._meta.label)
        value = getattr(record, field.attname) if kind else None
        if value:
            found.add(_place(kind, value, farm_of))
    found.discard(None)
    return found


def places_of(record, lines=None, farm_of=None):
    """``{(kind, id)}`` for every place the record, or one of its lines, names."""
    label = record._meta.label
    if label in _KIND:
        place = _place(_KIND[label], record.pk, farm_of)
        return {place} if place else set()
    if lines is None:
        lines = RECORDS.get(label, {}).get("lines", ())
    found = _own_places(record, farm_of)
    for accessor in lines:
        for line in getattr(record, accessor).all():
            found |= _own_places(line, farm_of)
    return found


def _limits(user):
    """``{kind: ids or None}``; None where the user has no limit of that kind."""
    from user.services.scoping import allowed_ids, farm_ids_for

    return {"farm": farm_ids_for(user),
            "warehouse": allowed_ids(user, "sectors"),
            "branch": allowed_ids(user, "branches"),
            "line": allowed_ids(user, "lines")}


def limits_for(user):
    """The user's limits, or None where nothing limits them.  Worked out once
    by a caller that is about to ask about many records."""
    from user.services.scoping import is_unscoped

    return None if is_unscoped(user) else _limits(user)


def names_places(model):
    """Whether a record of this kind can belong to a place at all."""
    label = model._meta.label
    if label in _KIND or label in RECORDS:
        return True
    return any(field.is_relation and field.related_model._meta.label in _KIND
               for field in model._meta.fields)


def reach(user, record, lines=None, limits=None, farm_of=None):
    """``(may_view, may_change)`` for this record under the user's limits."""
    if limits is None:
        limits = limits_for(user)
    if limits is None:
        return True, True
    if (record._meta.label == "broiler.BroilerLine" and limits["line"] is not None
            and record.pk not in limits["line"]):
        return False, False
    counted = [(kind, pk) for kind, pk in places_of(record, lines, farm_of)
               if limits[kind] is not None]
    if not counted:
        return True, True
    inside = [pk in limits[kind] for kind, pk in counted]
    return any(inside), all(inside)


def _place_columns(model):
    """``(kind, lookup, column)`` for every place ``model`` itself can name:
    what to compare with the limit, and the model's own column that says whether
    anything is filled in.  A batch counts as the farm it is on."""
    own = _KIND.get(model._meta.label)
    if own:
        # A place is its own place, as in places_of.
        column = "broiler_farm_id" if own == "batch" else "pk"
        yield ("farm" if own == "batch" else own), column, column
        return
    for field in model._meta.fields:
        if not field.is_relation:
            continue
        kind = _KIND.get(field.related_model._meta.label)
        if kind == "batch":
            yield "farm", field.name + "__broiler_farm_id", field.attname
        elif kind:
            yield kind, field.attname, field.attname


def records_in_reach(user, qs, lines=None):
    """``qs`` narrowed to the records this user may open: the rule of
    :func:`reach`, asked of the database, for lists and reports.

    A record stays when any limited place on it is the user's, or when it names
    no place of a kind they are limited to.  Pass a queryset that has not been
    sliced yet.
    """
    limits = limits_for(user)
    if limits is None:
        return qs
    model = qs.model
    if lines is None:
        lines = RECORDS.get(model._meta.label, {}).get("lines", ())

    inside, placed = Q(), Q()
    counted = False
    for kind, lookup, column in _place_columns(model):
        if limits[kind] is None:
            continue
        counted = True
        inside |= Q(**{lookup + "__in": limits[kind]})
        placed |= Q(**{column + "__isnull": False})

    # A place on a line is asked about with EXISTS: a record with several lines
    # is still listed once, and "no line names a place" stays quick on a large
    # table, which "not in (a list of numbers)" does not.
    for accessor in lines:
        relation = model._meta.get_field(accessor)
        own_lines = relation.related_model._default_manager.filter(
            **{relation.field.name: OuterRef("pk")})
        for kind, lookup, column in _place_columns(relation.related_model):
            if limits[kind] is None:
                continue
            counted = True
            inside |= Q(Exists(own_lines.filter(**{lookup + "__in": limits[kind]})))
            placed |= Q(Exists(own_lines.filter(**{column + "__isnull": False})))
    return qs.filter(inside | ~placed) if counted else qs


def viewable_ids(model, ids, limits, through=None):
    """Of these record numbers, the ones that may be read under ``limits``.

    ``through`` gives the record that holds the place where the numbered one
    does not, such as the voucher behind a payment line.
    """
    from broiler.models import BroilerBatch

    lines = RECORDS.get(model._meta.label, {}).get("lines", ())
    records = model._default_manager.filter(pk__in=list(ids)).prefetch_related(*lines)
    farm_of = dict(BroilerBatch.objects.values_list("id", "broiler_farm_id"))
    shown = set()
    for record in records:
        holder = through(record) if through else record
        if holder is None or reach(None, holder, limits=limits, farm_of=farm_of)[0]:
            shown.add(record.pk)
    return shown


def record_for(url_name, view_kwargs):
    """``(record, lines)`` this address names, or ``(None, None)``: an address
    not listed, or a number nothing has -- which the screen answers itself."""
    entry = BY_URL.get(url_name)
    if entry is None:
        return None, None
    label, kwarg, lines = entry
    number = (view_kwargs or {}).get(kwarg)
    if number is None:
        return None, None
    record = apps.get_model(label)._default_manager.filter(pk=number).first()
    return record, (lines if record is not None else None)
