"""A register row on the phone carries one key figure beside the status. It is the register's own column, so
nothing is calculated here, and an app that does not know the field simply ignores it."""
from layer import api as layer_api
from layer.tests.test_api import BASE, ApiBase
from layer.views import DOCS


class RowFigureTests(ApiBase):
    def test_every_named_figure_is_a_column_the_register_has(self):
        for key, label in layer_api.KEY_FIGURE.items():
            with self.subTest(doc=key):
                self.assertIn(key, DOCS)
                self.assertIn(label, DOCS[key]["headers"])

    def test_a_register_row_names_its_figure_and_gives_it_as_the_website_shows_it(self):
        self.make_record()
        row = self.data(self.client.get(f"{BASE}/docs/daily_record/"))[0]
        self.assertEqual(row["figure"], {"label": "Dead", "value": 8})
        self.assertEqual(row["cells"][4], 8)                              # the same column, not a new calculation

    def test_the_record_carries_it_too(self):
        rec = self.make_record()
        detail = self.data(self.client.get(f"{BASE}/docs/daily_record/{rec.pk}/"))
        self.assertEqual(detail["figure"], {"label": "Dead", "value": 8})

    def test_the_existing_fields_of_a_row_are_unchanged(self):
        self.make_record()
        row = self.data(self.client.get(f"{BASE}/docs/daily_record/"))[0]
        for name in ("id", "number", "date", "status", "status_label", "cells"):
            self.assertIn(name, row)
        self.assertEqual(len(row["cells"]), 7)

    def test_a_register_with_no_named_figure_sends_none(self):
        self.assertNotIn("flock_closure", layer_api.KEY_FIGURE)
        cfg = DOCS["flock_closure"]
        self.assertIsNone(layer_api._key_figure(cfg, ["N", "d", "f", "r"]))

    def test_a_blank_figure_is_left_out_rather_than_shown_as_a_dash(self):
        cfg = DOCS["daily_record"]
        cells = ["N", "d", "f", "s", "-", 0, 0]
        self.assertIsNone(layer_api._key_figure(cfg, cells))
        self.assertEqual(layer_api._key_figure(cfg, ["N", "d", "f", "s", 0, 0, 0]), {"label": "Dead", "value": 0})


class AwaitingActionTests(ApiBase):
    def figures(self):
        return {f["label"]: f["value"] for f in self.data(self.client.get(f"{BASE}/summary"))}

    def test_nothing_is_shown_when_nothing_waits(self):
        self.make_record()                                                # a draft is not waiting for anyone
        self.assertNotIn("Awaiting Action", self.figures())

    def test_entries_submitted_but_not_posted_are_counted_across_registers(self):
        from datetime import date

        from layer.models import LayerDailyRecord, WorkflowDocument
        for day, status in ((10, WorkflowDocument.SUBMITTED), (11, WorkflowDocument.VERIFIED), (12, WorkflowDocument.POSTED)):
            LayerDailyRecord.objects.create(date=date(2026, 3, day), flock=self.w["flock"], shed=self.w["shed_a"],
                                            mortality=1, culls=0, status=status)
        self.assertEqual(self.figures()["Awaiting Action"], 2)

    def test_the_older_figures_are_unchanged(self):
        self.assertTrue({"Active Flocks", "Live Birds", "Eggs Today"} <= set(self.figures()))


class ReportTotalsTests(ApiBase):
    def test_every_report_sends_its_totals_as_heading_and_value_pairs(self):
        for tab, _title in layer_api._report_items():
            with self.subTest(report=tab):
                body = self.data(self.client.get(f"{BASE}/reports/{tab}/"))
                self.assertIsInstance(body["totals"], list)
                for pair in body["totals"]:
                    self.assertEqual(len(pair), 2)
                    self.assertTrue(all(isinstance(x, str) for x in pair))

    def test_the_totals_are_the_ones_the_screen_leads_with_and_the_closing_row_stays_in_the_rows(self):
        from layer.views import report_payload
        rows = [["A", "1", "5"], ["B", "2", "6"], ["Total", "3", "11"]]
        body = report_payload("T", ["Name", "Dead", "Eggs"], rows, {"show": []}, "", None)
        self.assertEqual(body["totals"], [["Dead", "3"], ["Eggs", "11"]])
        self.assertEqual(body["rows"][-1], ["Total", "3", "11"])        # an older app still shows it
        cards = [("Birds", "12"), ("Eggs", "40")]
        self.assertEqual(report_payload("T", ["Name"], rows, {"show": []}, "", cards)["totals"],
                         [["Birds", "12"], ["Eggs", "40"]])

    def test_a_report_with_no_closing_row_has_no_totals(self):
        from layer.views import report_payload
        self.assertEqual(report_payload("T", ["Name", "n"], [["A", "1"]], {"show": []}, "")["totals"], [])
