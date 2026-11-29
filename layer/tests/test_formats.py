"""One way of writing numbers on every Layer screen: Indian grouping, money to two places, rates without
trailing zeros. Display only - exports to a spreadsheet and the stored values keep plain numbers."""
from decimal import Decimal

from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from layer import formats
from layer.tests.factories import sales_world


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

    def test_the_flock_page_and_the_dashboard_group_bird_numbers(self):
        flock = self.w["flock"]
        self.assertContains(self.client.get(reverse("layer_flock_detail", args=[flock.pk])),
                            formats.number(flock.live_birds()))
        self.assertContains(self.client.get(reverse("layer_dashboard")), formats.number(flock.live_birds()))

    def test_every_register_sends_plain_numbers_to_a_spreadsheet(self):
        page = self.client.get(reverse("layer_sales_order_list"))
        self.assertContains(page, "customizeData: ungroup")
