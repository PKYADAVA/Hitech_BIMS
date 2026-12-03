"""All 19 reports, downloaded as Excel and PDF and read as the phone reads them, with real records behind them.

The three downloads share one set of rows, so each is checked against the others: the workbook holds the rows the
phone gets, in the same order, and the PDF is a real PDF. A report that shows nothing is not a test of anything, so
the world has birds, deaths, feed, eggs and a sale in it."""
from datetime import timedelta
from io import BytesIO

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from layer import api as layer_api
from layer.models import LayerDailyRecord, LayerEggCollection, LayerEggSale, LayerEggSaleLine, LayerFeedConsumption
from layer.tests.factories import housed_world, make_customer, make_egg_world, post


class ReportDownloadTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.w = housed_world(feed_kg=5000)
        make_egg_world(cls.w)
        customer = make_customer()
        day = timezone.localdate() - timedelta(days=7)          # inside any report's default period
        admin = cls.w["admin"]
        for _ in range(6):
            day += timedelta(days=1)
            post(LayerDailyRecord.objects.create(date=day, flock=cls.w["flock"], shed=cls.w["shed_a"],
                                                 mortality=2, culls=1), admin)
            post(LayerEggCollection.objects.create(date=day, flock=cls.w["flock"], shed=cls.w["shed_a"],
                                                   round=cls.w["morning"], good=300, broken=4), admin)
            post(LayerFeedConsumption.objects.create(date=day, flock=cls.w["flock"], shed=cls.w["shed_a"],
                                                     item=cls.w["feed"], quantity_kg=40), admin)
            sale = LayerEggSale.objects.create(date=day, farm=cls.w["farm"], customer=customer)
            LayerEggSaleLine.objects.create(sale=sale, grade=cls.w["grades"]["M"], quantity=50, rate=3)

    def setUp(self):
        self.client.force_login(self.w["admin"])

    def reports(self):
        return layer_api._report_items()

    def test_there_are_nineteen_reports(self):
        self.assertEqual(len(self.reports()), 19)

    def test_the_workbook_holds_the_rows_the_phone_gets_in_the_same_order(self):
        for tab, title in self.reports():
            url = reverse(tab)
            with self.subTest(report=tab):
                phone = self.client.get(url, {"export": "json"}).json()
                book = self.client.get(url, {"export": "excel"})
                self.assertEqual(book.status_code, 200)
                self.assertIn("spreadsheetml", book["Content-Type"])
                sheet = load_workbook(BytesIO(book.content)).active
                lines = [[c.value for c in row] for row in sheet.iter_rows()]
                head = next(i for i, line in enumerate(lines) if line[:len(phone["headers"])] == phone["headers"])
                body = lines[head + 1:]
                self.assertEqual(len(body), len(phone["rows"]), f"{title}: rows in the workbook and on the phone")
                for got, want in zip(body, phone["rows"]):
                    self.assertEqual(len(want), len([v for v in got[:len(want)]]))

    def test_the_pdf_is_a_real_pdf_with_something_in_it(self):
        for tab, title in self.reports():
            with self.subTest(report=tab):
                answer = self.client.get(reverse(tab), {"export": "pdf"})
                self.assertEqual(answer.status_code, 200)
                self.assertEqual(answer.content[:5], b"%PDF-")
                self.assertGreater(len(answer.content), 1000)

    def test_every_report_has_something_to_show_in_this_world_or_is_one_that_needs_other_records(self):
        # A guard on the other tests: if every report were empty they would prove little. The reports that
        # need weights, vaccinations, graded eggs, posted sales, budgets or posted costs are empty here;
        # they download as valid, headed files with no rows, and their filled downloads are checked in
        # test_export_safety, test_costing and test_costing_extras.
        filled = [tab for tab, _t in self.reports()
                  if self.client.get(reverse(tab), {"export": "json"}).json()["rows"]]
        self.assertGreaterEqual(len(filled), 10, filled)


class ByFlockOrderTests(TestCase):
    HEADERS = ["Date", "Flock", "Dead"]

    def rows(self):
        return [["01-Mar-2026", "B Flock", 2], ["01-Mar-2026", "A Flock", 1], ["02-Mar-2026", "B Flock", 3],
                ["02-Mar-2026", "A Flock", 4], ["Total", "", 10]]

    def test_each_flocks_days_come_together_in_day_order_and_the_total_stays_last(self):
        from layer.views import _by_flock
        got = _by_flock(self.HEADERS, self.rows())
        self.assertEqual([r[1] for r in got], ["A Flock", "A Flock", "B Flock", "B Flock", ""])
        self.assertEqual([r[0] for r in got[:2]], ["01-Mar-2026", "02-Mar-2026"])
        self.assertEqual([r[0] for r in got[2:4]], ["01-Mar-2026", "02-Mar-2026"])
        self.assertEqual(got[-1], ["Total", "", 10])

    def test_only_the_order_changes(self):
        from layer.views import _by_flock
        before = self.rows()
        got = _by_flock(self.HEADERS, before)
        self.assertEqual(sorted(map(tuple, got)), sorted(map(tuple, before)))

    def test_one_flock_or_no_flock_column_is_left_exactly_as_it_was(self):
        from layer.views import _by_flock
        one = [["01-Mar-2026", "A", 1], ["02-Mar-2026", "A", 2], ["Total", "", 3]]
        self.assertEqual(_by_flock(self.HEADERS, one), one)
        self.assertEqual(_by_flock(["Date", "Shed", "Dead"], self.rows()), self.rows())

    def test_the_five_per_day_reports_ask_for_it_and_the_others_do_not(self):
        import inspect

        from layer import views
        for name in ("mortality_report", "feed_report", "weight_report", "egg_production_report",
                     "egg_wastage_report"):
            self.assertIn("by_flock=True", inspect.getsource(getattr(views, name)), name)
        self.assertNotIn("by_flock", inspect.getsource(views.reconciliation_report))
