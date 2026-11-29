"""The boxes that repeat for each egg grade (or counted item) stand in a table, one row each."""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from layer.forms import (LayerEggDispatchForm, LayerEggGradingForm, LayerEggSaleForm, LayerEggSaleReturnForm,
                         LayerEggTransferForm, LayerSalesOrderForm, LayerStockVerificationForm,
                         LayerDailyRecordForm, LayerEggPackingForm)
from layer.models import LayerSalesOrder
from layer.tests.factories import make_customer, sales_world

#: page -> (form, columns by prefix)
PAGES = {
    "layer_egg_sale_add": (LayerEggSaleForm, ["qty", "rate", "tax", "back", "lost"]),
    "layer_sales_order_add": (LayerSalesOrderForm, ["qty", "rate"]),
    "layer_egg_dispatch_add": (LayerEggDispatchForm, ["qty"]),
    "layer_egg_sale_return_add": (LayerEggSaleReturnForm, ["qty"]),
    "layer_egg_grading_add": (LayerEggGradingForm, ["grade"]),
    "layer_egg_transfer_add": (LayerEggTransferForm, ["qty"]),
}


class GradeGridTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.grades = [self.w["grades"][code] for code in ("S", "M", "L")]

    def test_each_form_gives_one_row_per_grade_with_its_own_columns(self):
        for name, (form_class, columns) in PAGES.items():
            grid = form_class(user=self.admin).grid()
            self.assertEqual([c["key"] for c in grid["columns"]], columns, name)
            self.assertEqual([r["title"] for r in grid["rows"]],
                             [f"{g.code} - {g.name}" for g in self.grades], name)
            self.assertEqual(grid["subject"], "Grade", name)

    def test_every_box_is_on_the_page_exactly_once_under_its_own_name(self):
        for name, (form_class, _) in PAGES.items():
            html = self.client.get(reverse(name)).content.decode()
            self.assertEqual(html.count('class="table table-sm table-bordered align-middle mb-0 layer-grid"'), 1, name)
            for field in form_class(user=self.admin).fields:
                self.assertEqual(html.count(f'name="{field}"'), 1, f"{name} {field}")

    def test_a_box_keeps_its_full_name_for_those_who_cannot_see_the_columns(self):
        grade = self.grades[1]
        html = self.client.get(reverse("layer_sales_order_add")).content.decode()
        self.assertIn(f'aria-label="Grade {grade.code} - eggs"', html)

    def test_notes_that_are_the_same_on_every_row_are_said_once_per_column(self):
        columns = {c["key"]: c for c in LayerSalesOrderForm(user=self.admin).grid()["columns"]}
        self.assertEqual(columns["rate"]["note"], "Blank = rate master")
        self.assertEqual(columns["qty"]["note"], "")

    def test_grading_shows_each_grades_weight_band_and_a_return_says_what_is_counted(self):
        form = LayerEggGradingForm(user=self.admin)
        note = form.grid()["rows"][0]["note"]
        self.assertEqual(note, form.fields[f"grade_{self.grades[0].pk}"].help_text)
        self.assertRegex(note, r"^0(\.0)?-46(\.0)? g$")
        self.assertEqual(LayerEggSaleReturnForm(user=self.admin).grid()["columns"][0]["title"], "Eggs returned")

    def test_a_stock_count_has_a_row_for_each_item(self):
        form = LayerStockVerificationForm(user=self.admin, initial={"farm": self.w["farm"].pk})
        grid = form.grid()
        self.assertEqual((grid["subject"], [c["title"] for c in grid["columns"]]), ("Item", ["Counted"]))
        self.assertEqual(len(grid["rows"]), len(form.items))
        self.assertLessEqual({r["note"] for r in grid["rows"]}, {"eggs", "feed or medicine"})

    def test_a_form_without_grade_boxes_has_no_table(self):
        for form_class in (LayerDailyRecordForm, LayerEggPackingForm):
            self.assertIsNone(form_class(user=self.admin).grid(), form_class.__name__)
        # the table itself: the page script names its class on every entry form
        for name in ("layer_daily_record_add", "layer_breed_add"):
            self.assertNotContains(self.client.get(reverse(name)), 'mb-0 layer-grid"')

    def test_saving_through_the_table_and_a_refused_row_work_as_before(self):
        m = self.grades[1]
        body = {"date": date(2026, 3, 11).isoformat(), "farm": self.w["farm"].pk, "customer": make_customer().pk,
                f"qty_{m.pk}": "900"}
        self.assertEqual(self.client.post(reverse("layer_sales_order_add"), body).status_code, 302)
        order = LayerSalesOrder.objects.get()
        self.assertEqual([(line.grade_id, line.quantity) for line in order.lines.all()], [(m.pk, 900)])
        refused = self.client.post(reverse("layer_sales_order_add"), {**body, f"qty_{m.pk}": "-1"})
        self.assertContains(refused, "Ensure this value is greater than or equal to 0.")
        self.assertContains(refused, 'id="layer-form-refused"')

    def test_the_attachments_fold_and_the_narration_stands_above_the_buttons(self):
        html = self.client.get(reverse("layer_egg_grading_add")).content.decode()
        self.assertIn('id="layer-attach-more">', html)                       # closed when nothing is attached
        self.assertLess(html.index('id="layer-attach-more"'), html.index('id="narration-preview"'))
        self.assertLess(html.index('id="narration-preview"'), html.index('class="layer-actions"'))
        refused = self.client.post(reverse("layer_egg_grading_add"), {"date": ""}).content.decode()
        self.assertIn('id="layer-attach-more" open>', refused)
