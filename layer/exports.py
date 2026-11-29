"""Excel output for Layer reports.

The ERP has no shared export service - each report writes its own workbook - so
this is the Layer module's single small helper, used by every Layer report.
"""
from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone

from layer import formats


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
        ws.append([criteria])
    ws.append([])
    ws.append(list(headers))
    header_row = ws.max_row
    for cell in ws[header_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for row in rows:
        ws.append(list(row))
    for i, header in enumerate(headers, start=1):
        width = max([len(str(header))] + [len(str(r[i - 1])) for r in rows if i - 1 < len(r)] + [8])
        ws.column_dimensions[get_column_letter(i)].width = min(width + 2, 50)
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)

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
    story = [Paragraph(_company_name() or title, st["title"]),
             Paragraph(f"{title} - printed {timezone.localdate():%d-%b-%Y}"
                       + (f"<br/>{criteria}" if criteria else ""), st["sub"]), Spacer(1, 4)]
    data = [[Paragraph(str(h), st["head"]) for h in headers]]
    for r in rows:
        data.append([Paragraph(str(formats.number(c)), st["cell"]) for c in r])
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
    story = [Paragraph(_company_name() or title, st["title"]),
             Paragraph(f"{title} {number} - {status}" + (f"<br/>{subtitle}" if subtitle else ""), st["sub"]),
             Spacer(1, 6)]

    def block(data, widths):
        t = Table([[Paragraph(f"<b>{a}</b>", st["body"]), Paragraph(str(formats.number(b)), st["body"])]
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
