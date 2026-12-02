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


class GradeGroupTests(ApiBase):
    def setUp(self):
        super().setUp()
        from layer.tests.factories import make_egg_world
        make_egg_world(self.w)

    def fields(self):
        manifest = self.data(self.client.get(f"{BASE}/manifest"))
        item = next(i for s in manifest["sections"] for i in s["items"] if i["key"] == "egg_sale")
        return {f["name"]: f for f in item["fields"]}

    def test_every_grade_box_names_its_grade_and_the_dispatch_only_boxes_name_the_dispatch(self):
        from layer.models import LayerEggGrade
        fields = self.fields()
        grades = list(LayerEggGrade.objects.filter(is_active=True))
        self.assertTrue(grades)
        for g in grades:
            for part in ("qty", "rate", "tax", "back", "lost"):
                with self.subTest(grade=g.code, part=part):
                    self.assertEqual(fields[f"{part}_{g.pk}"]["group"], f"Grade {g.code}")
            self.assertEqual(fields[f"back_{g.pk}"]["only_with"], "dispatch")
            self.assertEqual(fields[f"lost_{g.pk}"]["only_with"], "dispatch")
            self.assertNotIn("only_with", fields[f"qty_{g.pk}"])

    def test_the_header_boxes_carry_no_group_and_the_order_is_unchanged(self):
        fields = self.fields()
        names = list(fields)
        for head in ("date", "farm", "customer", "dispatch", "order"):
            self.assertNotIn("group", fields[head])
        self.assertEqual(names[:5], ["date", "farm", "customer", "dispatch", "order"])

    def test_other_forms_send_no_hints(self):
        manifest = self.data(self.client.get(f"{BASE}/manifest"))
        item = next(i for s in manifest["sections"] for i in s["items"] if i["key"] == "daily_record")
        self.assertFalse(any("group" in f or "only_with" in f for f in item["fields"]))
