"""What people type is data in Layer's downloads: a name, a remark or a reason can neither run as a formula
in a spreadsheet nor break or restyle a PDF."""
from io import BytesIO
from unittest import mock

from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from openpyxl import load_workbook
from reportlab import platypus

from layer import exports
from layer.tests.factories import post, sales_world
from layer.tests.test_commercial import make_sale

#: Text someone could really type, or paste, into a name or a remark.
AWKWARD = ["=1+1", '=HYPERLINK("http://example.invalid","click")', "Rahman & Sons", "A<b Traders", "R<<D",
           "Eggs <br> Co", "<font size=40>BIG</font>", "&amp; as typed", "Weight <46 g"]
PASTED = "Line one\x0bLine two\x07"


def sheet_of(response):
    return load_workbook(BytesIO(response.content)).active


class ExcelTests(SimpleTestCase):
    def test_text_stays_text_wherever_it_lands_in_the_sheet(self):
        for text in AWKWARD:
            sheet = sheet_of(exports.excel_response("T", [text], [[text]], text))
            cells = [c for line in sheet.iter_rows() for c in line if c.value is not None]
            self.assertEqual([c.data_type for c in cells if c.data_type == "f"], [], text)
            self.assertEqual([c.value for c in cells], ["T", text, text, text], text)

    def test_pasted_control_characters_do_not_stop_the_download(self):
        sheet = sheet_of(exports.excel_response("T", ["Remarks"], [[PASTED]], PASTED))
        self.assertEqual(sheet.cell(sheet.max_row, 1).value, "Line one Line two ")


class PdfTests(SimpleTestCase):
    def printed(self, make):
        """The text of every paragraph the PDF is made of, as it will be printed."""
        seen = []

        class Seen(platypus.Paragraph):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                seen.append(" ".join(self.getPlainText().split()))

        with mock.patch.object(platypus, "Paragraph", Seen), \
                mock.patch.object(exports, "_company_name", return_value="A<b & Co"):
            response = make()
        self.assertEqual(response.content[:5], b"%PDF-")
        return seen

    def test_a_report_prints_what_was_typed(self):
        for text in AWKWARD:
            seen = self.printed(lambda: exports.pdf_response("Report", [text], [[text]], f"Customer: {text}"))
            self.assertEqual(seen.count(text), 2, text)                       # the heading and the cell
            self.assertEqual(seen[0], "A<b & Co", text)
            self.assertTrue(any(line.endswith(f"Customer: {text}") for line in seen), text)

    def test_a_record_prints_what_was_typed(self):
        for text in AWKWARD:
            seen = self.printed(lambda: exports.document_pdf_response(
                "Egg Sale", "LES-1", "Posted", text, [(text, text)], narration=text, stamps=[("Created", text)],
                links=[("Issue", text)]))
            self.assertGreaterEqual(seen.count(text), 5, text)      # label, value, narration, stamp and link
            self.assertTrue(any(line.endswith(text) and "Posted" in line for line in seen), text)


class RealScreenTests(TestCase):
    def test_a_customer_with_an_awkward_name_does_not_spoil_any_download(self):
        w = sales_world()
        self.client.force_login(w["admin"])
        w["customer"].name = "=A<b & Co"
        w["customer"].save()
        w["customer"].refresh_from_db()
        name = w["customer"].name                                   # as the ERP stores it
        self.assertTrue(name.startswith("=") and "<" in name, name)
        sale = post(make_sale(w), w["admin"])
        report = reverse("layer_customer_outstanding_report")
        sheet = sheet_of(self.client.get(report, {"export": "excel"}))
        cells = [c for line in sheet.iter_rows() for c in line]
        self.assertIn(name, [c.value for c in cells])
        self.assertNotIn("f", [c.data_type for c in cells])
        for url in (report, reverse("layer_egg_sale_detail", args=[sale.pk])):
            answer = self.client.get(url, {"export": "pdf"})
            self.assertEqual((answer.status_code, answer.content[:5]), (200, b"%PDF-"), url)
