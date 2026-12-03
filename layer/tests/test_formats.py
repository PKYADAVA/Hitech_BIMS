"""One way of writing numbers on every Layer screen: Indian grouping, money to two places, rates without
trailing zeros. Display only - exports to a spreadsheet and the stored values keep plain numbers."""
from decimal import Decimal

from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from layer import formats
from layer.tests.factories import post, sales_world
from layer.tests.test_commercial import make_sale


class NumberTests(SimpleTestCase):
    def test_indian_grouping(self):
        for value, shown in ((0, "0"), (999, "999"), (1000, "1,000"), (20770, "20,770"), (100000, "1,00,000"),
                             (12548200, "1,25,48,200"), (-100000, "-1,00,000")):
            self.assertEqual(formats.number(value), shown, value)

    def test_decimals_keep_two_places_and_lose_longer_trailing_zeros(self):
        for value, shown in (("3200.00", "3,200.00"), ("0.50", "0.50"), ("5.6000", "5.6"), ("5.0000", "5"),
                             ("5.1250", "5.125"), ("1490.500", "1,490.5"), ("877.000", "877"), ("1E+3", "1,000")):
            self.assertEqual(formats.number(Decimal(value)), shown, value)

    def test_text_yes_and_no_and_nothing_are_left_alone(self):
        for value in ("LES-00001", "20770", "-", True, False, None, 12.5):
            self.assertIs(formats.number(value), value)

    def test_money_counts_and_changes(self):
        self.assertEqual(formats.money(Decimal("5599994.4")), "55,99,994.40")
        self.assertEqual((formats.money(None), formats.money(Decimal("-1250"))), ("0.00", "-1,250.00"))
        self.assertEqual(formats.money(Decimal("-0.001")), "0.00")                    # never "-0.00"
        self.assertEqual(formats.whole(Decimal("100000.5")), "1,00,001")
        self.assertEqual((formats.signed(500), formats.signed(-1200), formats.signed(0)), ("+500", "-1,200", "0"))

    def test_eggs_are_whole_unless_stock_really_holds_a_part(self):
        self.assertEqual(formats.eggs(Decimal("62006.00")), "62,006")
        self.assertEqual(formats.eggs(Decimal("10.50")), "10.50")
        self.assertEqual(formats.plain_count(Decimal("62006.00")), 62006)
        self.assertIsInstance(formats.plain_count(Decimal("62006.00")), int)
        self.assertEqual(formats.plain_count(Decimal("10.50")), Decimal("10.50"))

    def test_a_formatted_number_remembers_the_number_and_how_many_places_it_shows(self):
        for shown, value, shape in (
                (formats.money(Decimal("390000")), Decimal("390000.00"), "#,##0.00"),
                (formats.money(Decimal("-387500")), Decimal("-387500.00"), "#,##0.00"),
                (formats.number(125000), Decimal("125000"), "#,##0"),
                (formats.number(Decimal("6.1879")), Decimal("6.1879"), "#,##0.0000"),
                (formats.number(Decimal("5.1000")), Decimal("5.1"), "#,##0.0"),
                (formats.signed(500), Decimal("500"), "+#,##0;-#,##0;#,##0"),
                (formats.signed(-3), Decimal("-3"), "#,##0"),
                (formats.whole(Decimal("100000.5")), Decimal("100001"), "#,##0"),
                (formats.eggs(Decimal("10.50")), Decimal("10.50"), "#,##0.00")):
            self.assertIsInstance(shown, formats.Figure, shown)
            self.assertEqual((shown.value, shown.excel_format), (value, shape), shown)

    def test_a_figure_still_behaves_as_its_text_and_a_sentence_is_only_text(self):
        import copy
        import json
        import pickle

        shown = formats.money(Decimal("1234567.5"))
        self.assertEqual(shown, "12,34,567.50")
        for again in (str(shown), json.loads(json.dumps(shown)), f"total {shown}"):
            self.assertNotIsInstance(again, formats.Figure)
        for again in (copy.deepcopy(shown), pickle.loads(pickle.dumps(shown))):
            self.assertEqual((again, again.value), (shown, Decimal("1234567.50")))
        self.assertIs(formats.number(shown), shown)                       # formatting it twice changes nothing

    def test_excel_takes_figures_as_numbers_and_leaves_look_alike_text_alone(self):
        from io import BytesIO

        from openpyxl import load_workbook

        from layer.exports import excel_response

        rows = [["1,000", "700.00", formats.money(700), formats.signed(1200), "-", "95%"],
                ["Total", "", formats.money(Decimal("390000")), formats.number(Decimal("6.1879")), "", ""]]
        sheet = load_workbook(BytesIO(excel_response("T", list("ABCDEF"), rows).content)).active
        first, total = list(sheet.iter_rows(min_row=sheet.max_row - 1))
        # text that merely looks like a number stays text; a printed percentage is the number, shown the same way
        self.assertEqual([c.value for c in first], ["1,000", "700.00", 700, 1200, "-", 0.95])
        self.assertEqual(first[5].number_format, "0%")
        self.assertEqual([c.data_type for c in first[2:4]], ["n", "n"])
        self.assertEqual((first[2].number_format, first[3].number_format),
                         ("#,##0.00", "+#,##0;-#,##0;#,##0"))
        self.assertEqual((total[0].value, total[2].value, total[3].value, total[3].number_format),
                         ("Total", 390000, 6.1879, "#,##0.0000"))

    def test_the_template_filters_show_nothing_for_nothing_and_keep_what_they_cannot_read(self):
        page = Template("{% load layer_format %}[{{ a|layer_num }}][{{ b|layer_money }}][{{ c|layer_count }}]"
                        "[{{ a|layer_money }}]")
        self.assertEqual(page.render(Context({"a": None, "b": "n/a", "c": 125000})), "[][n/a][1,25,000][]")


class ScreenTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.client.force_login(self.w["admin"])

    def test_a_register_and_a_report_group_numbers_and_excel_keeps_them_as_numbers(self):
        from io import BytesIO

        from openpyxl import load_workbook

        page = self.client.get(reverse("layer_flock_register_report"))
        self.assertEqual(page.status_code, 200)
        housed = self.w["flock"].birds_housed()
        self.assertGreater(housed, 999)
        self.assertContains(page, f"<td>{formats.number(housed)}</td>")
        book = load_workbook(BytesIO(self.client.get(reverse("layer_flock_register_report"),
                                                     {"export": "excel"}).content)).active
        self.assertIn(housed, [cell.value for row in book.iter_rows() for cell in row])

    def test_an_amount_column_in_a_report_can_be_added_up_in_excel(self):
        from io import BytesIO

        from openpyxl import load_workbook

        post(make_sale(self.w), self.w["admin"])
        url = reverse("layer_customer_outstanding_report")
        on_screen = self.client.get(url).context["rows"]
        amounts = [c for row in on_screen for c in row if isinstance(c, formats.Figure)]
        self.assertTrue(amounts)
        sheet = load_workbook(BytesIO(self.client.get(url, {"export": "excel"}).content)).active
        numbers = [c.value for row in sheet.iter_rows() for c in row if c.data_type == "n" and c.value is not None]
        self.assertEqual(sorted(Decimal(str(n)) for n in numbers), sorted(a.value for a in amounts))
        # the phone is still sent the text it shows
        sent = self.client.get(url, {"export": "json"}).json()["rows"]
        self.assertEqual(sent, [[str(c) for c in row] for row in on_screen])

    def test_the_flock_page_and_the_dashboard_group_bird_numbers(self):
        flock = self.w["flock"]
        self.assertContains(self.client.get(reverse("layer_flock_detail", args=[flock.pk])),
                            formats.number(flock.live_birds()))
        self.assertContains(self.client.get(reverse("layer_dashboard")), formats.number(flock.live_birds()))

    def test_every_register_sends_plain_numbers_to_a_spreadsheet(self):
        page = self.client.get(reverse("layer_sales_order_list"))
        self.assertContains(page, 'customizeData: kind[1] === "excel" ? ungroup : ungroupAsText')
