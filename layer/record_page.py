"""How a record page on the web is arranged: its key figures first, then its lines as a table, then the rest.

Arrangement only. A record's full description is still its ``detail_rows`` (in ``layer.views``), which the PDF
and the phone take whole. The web page lifts some of those rows into figure cards, by their labels, and shows
the rows marked with :func:`line_row` as one table instead. Nothing is worked out here: a card repeats a row's own
value, and a table shows what its lines and the record already hold.
"""
from layer import formats


class LineRow(tuple):
    """A ``detail_rows`` entry that describes one line of the record: the web page shows it in the table."""


def line_row(label, value):
    return LineRow((label, value))


#: record type -> the labels of the ``detail_rows`` shown as figure cards, in the order shown. A label a record
#: does not have (no tax, a move within one farm) is simply left out.
CARDS = {
    "daily_record": ("Opening birds", "Mortality", "Culling", "Closing birds"),
    "feed_consumption": ("Quantity (kg)", "Grams per bird", "Birds in shed"),
    "weight_record": ("Average weight (g)", "Uniformity", "Against standard", "Birds weighed"),
    "health_event": ("Birds treated", "Quantity", "Egg withdrawal"),
    "egg_collection": ("Total laid", "For grading", "Wasted"),
    "egg_grading": ("Ungraded eggs used", "Graded in total", "Wasted in grading", "Unaccounted"),
    "egg_inspection": ("Result", "Eggs inspected", "Defective in all", "Defect rate"),
    "egg_packing": ("Eggs packed", "Packs"),
    "egg_sale": ("Total eggs", "Eggs before tax", "Tax", "Total amount"),
    "egg_sale_return": ("Credit amount", "Tax credited"),
    "customer_receipt": ("Amount", "Mode"),
    "bird_sale": ("Birds sold", "Rate", "Total amount"),
    "flock_closure": ("Birds housed", "Reason"),
    "flock_expense": ("Amount", "Category"),
    "bird_transfer": ("Birds moved", "Died on the way", "Arrived"),
    "egg_transfer": ("Total eggs",),
    "sales_order": ("Total eggs", "Value before tax"),
    "egg_dispatch": ("Total eggs", "Bill"),
}

#: The two record types whose pages are written out by hand rather than from ``detail_rows``.
HAND_WRITTEN = {
    "chick_receipt": lambda o: [("Net live birds", o.net_birds), ("Rate per chick", formats.number(o.rate)),
                                ("Amount", formats.money(o.amount))],
    "placement": lambda o: [("Birds", o.quantity), ("Shed capacity", o.shed.capacity or "No limit")],
}


def _table(title, head, rows, foot=None):
    return {"title": title, "head": head, "rows": rows, "foot": foot} if rows else None


def _grade(grade):
    return f"{grade.code} - {grade.name}"


def _eggs_by_grade(record, extra=(), total=None):
    rows = [[_grade(l.grade), l.quantity] for l in record.lines.select_related("grade")] + list(extra)
    return _table("Eggs by grade", ["Grade", "Eggs"], rows, ["Total", total])


def _sale_lines(sale):
    lines = {l.grade_id: l for l in sale.lines.select_related("grade")}
    # a bill made from a dispatch also says what of each grade was not billed, billed lines or not
    short = {s.grade_id: s for s in sale.shortfalls.select_related("grade")} if sale.dispatch_id else {}
    grades = [l.grade for l in lines.values()] + [s.grade for pk, s in short.items() if pk not in lines]
    taxed = bool(sale.tax_amount)
    rows = []
    for grade in grades:
        billed, not_billed = lines.get(grade.pk), short.get(grade.pk)
        row = [_grade(grade), billed.quantity if billed else 0]
        if short:
            row += [not_billed.returned if not_billed else 0, not_billed.lost if not_billed else 0]
        row += [billed.rate, formats.money(billed.amount)] if billed else ["-", "-"]
        if taxed:
            row += [billed.tax_percent, formats.money(billed.tax_amount)] if billed else ["-", "-"]
        rows.append(row)
    head = ["Grade", "Eggs"] + (["Returned to store", "Broken or lost"] if short else []) + ["Rate", "Amount"]
    foot = ["Total", sale.total_eggs] + (["", ""] if short else []) + ["", formats.money(sale.taxable_amount)]
    if taxed:
        head += ["Tax %", "Tax"]
        foot += ["", formats.money(sale.tax_amount)]
    return _table("Eggs sold, by grade", head, rows, foot)


def _return_lines(sale_return):
    taxed = bool(sale_return.tax_amount)
    rows = [[_grade(l.grade), l.quantity, l.rate, formats.money(l.amount)]
            + ([l.tax_percent, formats.money(l.tax_amount)] if taxed else [])
            for l in sale_return.lines.select_related("grade")]
    head = ["Grade", "Eggs returned", "Rate", "Amount"] + (["Tax %", "Tax"] if taxed else [])
    return _table("Eggs returned, by grade", head, rows)


def _counted(verification):
    """The books are looked up when the count is posted, so before that there is nothing to show: a dash, not a
    false zero. (The owner chose on 2026-12-02 that the counter does not see the books while counting.)"""
    posted = verification.status == verification.POSTED
    rows = [[l.item.description or l.item.item_code, l.counted_qty, l.book_qty if posted else "-",
             formats.signed(l.difference) if posted else "-"]
            for l in verification.lines.select_related("item")]
    return _table("What was counted", ["Item", "Counted", "In the books", "Difference"], rows)


#: record type -> its lines as a table, or ``None`` when it has none. A sales order has its own table on its
#: page (ordered, supplied and still to supply).
LINES = {
    "egg_sale": _sale_lines,
    "egg_sale_return": _return_lines,
    "egg_grading": lambda o: _eggs_by_grade(o, total=o.graded_total),
    "egg_transfer": lambda o: _eggs_by_grade(o, extra=[["Ungraded", o.ungraded_qty]], total=o.total_eggs),
    "egg_dispatch": lambda o: _eggs_by_grade(o, total=o.total_eggs),
    "stock_verification": _counted,
}


def arrange(key, obj, detail_rows):
    """``(figure cards, rows left for the Details table, the lines table or None)``."""
    table = LINES[key](obj) if key in LINES else None
    wanted = CARDS.get(key, ())
    given = {str(label): value for label, value in detail_rows}
    cards = [(label, given[label]) for label in wanted if label in given]
    if key in HAND_WRITTEN:
        cards = HAND_WRITTEN[key](obj)
    carded = {label for label, _ in cards}
    rest = [row for row in detail_rows
            if str(row[0]) not in carded and not (table and isinstance(row, LineRow))]
    return cards, rest, table
