"""The figures shown beside the grade rows while an entry is typed: stock, what is left of an order or a sale,
the rate in force, amounts and totals.

Read-only: nothing here saves. Each figure comes from the same code that saving or posting uses (the egg rate
lookup, the lines' own sums, the posting's stock check, the order and return limits), so the page never works a
figure out for itself.

``grid_figures(form)`` takes a form after ``is_valid()``, finished or not, and returns
``{"rows": {grade pk: {"stock": "1,200", "amount": "...", "rate": "5.1000", "over": {column: why}}},
"titles": {column: heading}, "summary": [[label, value, is a problem]]}``, or ``None`` for a form without them.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from layer import forms
from layer.models import LayerEggRate, LayerStockSettings
from layer.services import stock


def _eggs(number):
    number = Decimal(str(number))
    return f"{int(number):,}" if number == number.to_integral_value() else f"{number:,.2f}"


def _money(value):
    return f"{Decimal(str(value or 0)):,.2f}"


def _day(data):
    return data.get("date") or timezone.localdate()


def _rows(form):
    return {g.pk: {"over": {}} for g in form.grades}


def _stock(form, rows, farm, day, wanted):
    """What the farm's egg store holds for each grade, as the posting will count it. ``wanted`` gives the eggs
    an entry takes of a grade; ``None`` when it takes none, so nothing is marked short."""
    if farm is None or farm.egg_store_id is None:
        return
    for grade in form.grades:
        have = stock.available_to(form.instance, grade.item_id, farm.egg_store_id, day)
        rows[grade.pk]["stock"] = _eggs(have)
        if wanted is not None and wanted(grade.pk) > have:
            rows[grade.pk]["over"]["stock"] = "not enough"


def _left_on_order(form, rows, order, wanted, **excluding):
    if order is None:
        return
    ordered = {line.grade_id: line.quantity for line in order.lines.all()}
    supplied = order.supplied_by_grade(**excluding)
    for grade in form.grades:
        left = max(ordered.get(grade.pk, 0) - supplied.get(grade.pk, 0), 0)
        rows[grade.pk]["pending"] = _eggs(left) if grade.pk in ordered else "-"
        if wanted(grade.pk) > left:
            rows[grade.pk]["over"]["pending"] = "more than is left"


def _priced(form, rows, customer, day):
    """The rate in force beside each grade, and each typed line's amount. Returns the lines."""
    lines = form.preview_lines()                       # also puts the totals on form.instance
    for grade in form.grades:
        rate = LayerEggRate.rate_for(grade, customer, day)
        rows[grade.pk]["rate"] = "" if rate is None else str(rate)
    for line in lines:
        rows[line.grade.pk]["amount"] = _money(line.amount) if line.rate else "no rate"
    return lines


def _sale(form):
    data, sale, rows = form.cleaned_data, form.instance, _rows(form)
    day, farm, dispatch = _day(data), data.get("farm"), data.get("dispatch")
    billed = lambda pk: data.get(f"qty_{pk}") or 0
    titles = {}
    if dispatch is None:
        _stock(form, rows, farm, day, billed)
    else:
        # nothing leaves the store again: what matters is what the dispatch sent
        titles["stock"] = "Dispatched"
        sent = {line.grade_id: line.quantity for line in dispatch.lines.all()}
        for grade in form.grades:
            went = sent.get(grade.pk, 0)
            rows[grade.pk]["stock"] = _eggs(went) if went else ""
            if billed(grade.pk) + (data.get(f"back_{grade.pk}") or 0) + (data.get(f"lost_{grade.pk}") or 0) > went:
                rows[grade.pk]["over"]["stock"] = "more than was sent"
    excluding = {"exclude_sale_pk": sale.pk}
    if dispatch is not None:
        excluding["exclude_dispatch_pk"] = dispatch.pk
    _left_on_order(form, rows, data.get("order"), billed, **excluding)
    lines = _priced(form, rows, data.get("customer"), day)
    summary = []
    if lines:
        summary = [["Eggs", _eggs(sale.total_eggs), False], ["Before tax", _money(sale.taxable_amount), False],
                   ["Tax", _money(sale.tax_amount), False]]
        if sale.freight_billed:
            summary.append(["Freight", _money(sale.freight_billed), False])
        summary.append(["Total", _money(sale.total_amount), False])
    return {"rows": rows, "titles": titles, "summary": summary}


def _order(form):
    data, rows = form.cleaned_data, _rows(form)
    day = _day(data)
    _stock(form, rows, data.get("farm"), day, None)       # an order takes nothing, so nothing is short
    lines = _priced(form, rows, data.get("customer"), day)
    summary = [["Eggs", _eggs(form.instance.total_eggs), False],
               ["Value before tax", _money(form.instance.total_amount), False]] if lines else []
    return {"rows": rows, "titles": {}, "summary": summary}


def _dispatch(form):
    data, rows = form.cleaned_data, _rows(form)
    wanted = lambda pk: data.get(f"qty_{pk}") or 0
    _stock(form, rows, data.get("farm"), _day(data), wanted)
    _left_on_order(form, rows, data.get("order"), wanted, exclude_dispatch_pk=form.instance.pk)
    total = sum(wanted(g.pk) for g in form.grades)
    return {"rows": rows, "titles": {}, "summary": [["Eggs", _eggs(total), False]] if total else []}


def _sale_return(form):
    data, rows = form.cleaned_data, _rows(form)
    sale = data.get("sale")
    summary = []
    if sale is not None:
        left = sale.returnable_by_grade(exclude_pk=form.instance.pk)
        sold = {line.grade_id: line for line in sale.lines.all()}
        priced = []
        for line in form.preview_lines():
            sale_line = sold.get(line.grade.pk)
            if sale_line is None:
                continue
            line.price_from(sale_line)
            priced.append(line)
            rows[line.grade.pk]["amount"] = _money(line.amount)
        for grade in form.grades:
            rows[grade.pk]["left"] = _eggs(left.get(grade.pk, 0))
            if (data.get(f"qty_{grade.pk}") or 0) > left.get(grade.pk, 0):
                rows[grade.pk]["over"]["left"] = "too many"
        if priced:
            form.instance.recalculate(priced)
            summary = [["Eggs", _eggs(sum(line.quantity for line in priced)), False],
                       ["Tax", _money(form.instance.tax_amount), False],
                       ["Credit", _money(form.instance.total_amount), False]]
    return {"rows": rows, "titles": {}, "summary": summary}


def _transfer(form):
    data, rows = form.cleaned_data, _rows(form)
    farm, day = data.get("from_farm"), _day(data)
    wanted = lambda pk: data.get(f"qty_{pk}") or 0
    _stock(form, rows, farm, day, wanted)
    ungraded = data.get("ungraded_qty") or 0
    total = ungraded + sum(wanted(g.pk) for g in form.grades)
    summary = [["Eggs to move", _eggs(total), False]] if total else []
    item = LayerStockSettings.get_solo().ungraded_egg_item
    if item is not None and farm is not None and farm.egg_store_id:
        have = stock.available_to(form.instance, item.pk, farm.egg_store_id, day)
        summary.append(["Ungraded in stock", _eggs(have), ungraded > have])
    return {"rows": rows, "titles": {}, "summary": summary}


def _grading(form):
    data = form.cleaned_data
    farm, day = data.get("farm"), _day(data)
    used, wasted = data.get("ungraded_used") or 0, data.get("wastage") or 0
    graded = sum(data.get(f"grade_{g.pk}") or 0 for g in form.grades)
    summary = []
    item = LayerStockSettings.get_solo().ungraded_egg_item
    if item is not None and farm is not None and farm.egg_store_id:
        have = stock.available_to(form.instance, item.pk, farm.egg_store_id, day)
        summary.append(["Ungraded in stock", _eggs(have), used > have])
    if used or graded or wasted:
        # the same sum the posting insists on: every egg used is graded or wasted
        unaccounted = used - graded - wasted
        summary += [["Used", _eggs(used), False], ["Graded", _eggs(graded), False], ["Wasted", _eggs(wasted), False],
                    ["Unaccounted", _eggs(unaccounted), unaccounted != 0]]
    return {"rows": {}, "titles": {}, "summary": summary}


BUILDERS = {forms.LayerEggSaleForm: _sale, forms.LayerSalesOrderForm: _order, forms.LayerEggDispatchForm: _dispatch,
            forms.LayerEggSaleReturnForm: _sale_return, forms.LayerEggTransferForm: _transfer,
            forms.LayerEggGradingForm: _grading}


def _keep_typed(form):
    """A rule across boxes ("only 70 can still be returned") takes the box it blames out of ``cleaned_data``:
    just the box that must be marked here. Each grade box that is sound on its own is read back."""
    grid = form.grid()
    for name in (grid["names"] if grid else ()):
        if name in form.errors and name not in form.cleaned_data:
            try:
                form.cleaned_data[name] = form.fields[name].clean(form[name].value())
            except ValidationError:
                pass                                      # not a number, or below nothing: leave it out


def grid_figures(form):
    build = BUILDERS.get(type(form))
    if build is None:
        return None
    _keep_typed(form)
    return build(form)
