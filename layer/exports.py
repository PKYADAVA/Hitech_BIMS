"""Excel output for Layer reports.

The ERP has no shared export service - each report writes its own workbook - so
this is the Layer module's single small helper, used by every Layer report.

What people type (names, remarks, reasons) is data in these files, never instructions: in Excel it stays
text even when it starts with "=", and in a PDF a "<" is printed, not read as formatting.
"""
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO
from xml.sax.saxutils import escape

from django.http import HttpResponse
from django.utils import timezone

from layer import formats


#: A percentage and a date as the Layer screens print them. In a workbook they are the number and the date
#: themselves, so a column of them can be summed, sorted and averaged; the cell still shows the same text.
_PERCENT = re.compile(r"^([+-]?\d+(?:\.\d+)?)%$")
_DAY = re.compile(r"^\d{2}-[A-Z][a-z]{2}-\d{4}$")


def _typed(value):
    """``(what goes into the cell, its number format or None)``. Anything that is not exactly a printed
    percentage or date stays as it is."""
    if isinstance(value, formats.Figure):
        return value.value, value.excel_format
    if isinstance(value, str):
        percent = _PERCENT.match(value)
        if percent:
            try:
                places = len(percent.group(1).partition(".")[2])
                shape = "0" + ("." + "0" * places if places else "") + "%"
                return Decimal(percent.group(1)) / 100, (f"+{shape};-{shape};{shape}" if value.startswith("+") else shape)
            except InvalidOperation:
                pass
        if _DAY.match(value):
            try:
                return datetime.strptime(value, "%d-%b-%Y"), "dd-mmm-yyyy"
            except ValueError:
                pass
    return _cell_value(value), None


def _cell_value(value):
    """What goes into a spreadsheet cell: a formatted figure as its number, and text without the control
    characters a workbook cannot hold (they arrive with text pasted from other programs)."""
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

    if isinstance(value, formats.Figure):
        return value.value
    if isinstance(value, str):
        return ILLEGAL_CHARACTERS_RE.sub(" ", value)
    return value


def _pdf_text(value):
    """A value as a PDF paragraph can take it: printed as it is, never read as markup."""
    return escape(str(value))


def excel_response(title, headers, rows, criteria="", filename=None):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    ws = wb.active
    ws.title = title[:31]
    ws.append([title])
    ws["A1"].font = Font(bold=True, size=14)
    if criteria:
        ws.append([_cell_value(criteria)])
    ws.append([])
    ws.append([_cell_value(h) for h in headers])
    header_row = ws.max_row
    for cell in ws[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for at, row in enumerate(rows, start=header_row + 1):
        # a figure the report formatted goes in as the number itself, shown with the same decimal places
        typed = [_typed(c) for c in row]
        ws.append([value for value, _shape in typed])
        for column, (_value, shape) in enumerate(typed, start=1):
            if shape:
                ws.cell(row=at, column=column).number_format = shape
    for i, header in enumerate(headers, start=1):
        width = max([len(str(header))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r)] + [8])
        ws.column_dimensions[get_column_letter(i)].width = min(width + 2, 50)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    # openpyxl takes any text starting with "=" for a formula. No Layer report writes one.
    for line in ws.iter_rows():
        for cell in line:
            if cell.data_type == "f":
                cell.data_type = "s"

    buf = BytesIO()
    wb.save(buf)
    name = filename or f"{title.replace(' ', '_')}_{timezone.localdate():%Y%m%d}.xlsx"
    resp = HttpResponse(
        buf.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{name}"'
    return resp


def _pdf_styles():
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("t", parent=base["Title"], fontSize=14, spaceAfter=2),
        "sub": ParagraphStyle("s", parent=base["Normal"], fontSize=8, textColor="#555555", spaceAfter=6),
        "cell": ParagraphStyle("c", parent=base["Normal"], fontSize=7.5, leading=9),
        "head": ParagraphStyle("h", parent=base["Normal"], fontSize=7.5, leading=9, textColor="#FFFFFF",
                               fontName="Helvetica-Bold"),
        "body": ParagraphStyle("b", parent=base["Normal"], fontSize=9, leading=11),
    }


def _company_name():
    try:
        from account.models import CompanyProfile
        return CompanyProfile.get_solo().name
    except Exception:
        return ""


def _pdf_response(buf, filename):
    resp = HttpResponse(buf.getvalue(), content_type="application/pdf")
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    return resp


def pdf_response(title, headers, rows, criteria="", filename=None):
    """A report as a PDF table: landscape when there are many columns, cells wrapped, the
    header row repeated on every page. Plain 'Rs.' is never needed - amounts arrive already
    formatted by the report, so no currency glyph (which needs a font) is drawn."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = _pdf_styles()
    wide = len(headers) > 6
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4) if wide else A4, leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm, title=title)
    story = [Paragraph(_pdf_text(_company_name() or title), st["title"]),
             Paragraph(_pdf_text(f"{title} - printed {timezone.localdate():%d-%b-%Y}")
                       + (f"<br/>{_pdf_text(criteria)}" if criteria else ""), st["sub"]), Spacer(1, 4)]
    data = [[Paragraph(_pdf_text(h), st["head"]) for h in headers]]
    for r in rows:
        data.append([Paragraph(_pdf_text(formats.number(c)), st["cell"]) for c in r])
    table = Table(data, repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F4E78")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#999999")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F3F6FA")]),
    ]))
    story.append(table)
    doc.build(story)
    return _pdf_response(buf, filename or f"{title.replace(' ', '_')}_{timezone.localdate():%Y%m%d}.pdf")


def document_pdf_response(title, number, status, subtitle, rows, narration="", stamps=(), links=()):
    """One document as a PDF: a heading, its details as label / value rows, the narration, who
    did what and when, and any inventory documents it generated."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    st = _pdf_styles()
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm,
                            bottomMargin=15 * mm, title=f"{title} {number}")
    story = [Paragraph(_pdf_text(_company_name() or title), st["title"]),
             Paragraph(_pdf_text(f"{title} {number} - {status}")
                       + (f"<br/>{_pdf_text(subtitle)}" if subtitle else ""), st["sub"]),
             Spacer(1, 6)]

    def block(data, widths):
        t = Table([[Paragraph(f"<b>{_pdf_text(a)}</b>", st["body"]),
                    Paragraph(_pdf_text(formats.number(b)), st["body"])]
                   for a, b in data],
                  colWidths=widths)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#999999")),
                               ("VALIGN", (0, 0), (-1, -1), "TOP"),
                               ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#F3F6FA"))]))
        return t

    story.append(block(list(rows) + ([("Narration", narration)] if narration else []), [55 * mm, 125 * mm]))
    if stamps:
        story += [Spacer(1, 8), Paragraph("<b>Workflow</b>", st["body"]), block(list(stamps), [55 * mm, 125 * mm])]
    if links:
        story += [Spacer(1, 8), Paragraph("<b>Inventory documents generated</b>", st["body"]),
                  block(list(links), [55 * mm, 125 * mm])]
    doc.build(story)
    return _pdf_response(buf, f"{title.replace(' ', '_')}_{number}.pdf")
