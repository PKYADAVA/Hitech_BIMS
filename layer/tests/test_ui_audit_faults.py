"""The faults found by the screen audit (LAYER_UI_AUDIT.md, section 2)."""
from datetime import date, timedelta
from unittest import mock

from django.test import TestCase
from django.urls import reverse

from layer.models import (LayerDailyRecord, LayerEquipment, LayerFlockClosure, LayerSalesOrder,
                          LayerSalesOrderLine, WorkflowDocument)
from layer.tests.factories import (housed_world, make_customer, make_egg_world, make_world, plain_user, post,
                                   superuser)
from layer.views import delete_note

D = date(2026, 3, 10)


class ReportBase(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def days(self, count):
        """``count`` posted daily records, one bird dead in each."""
        for n in range(count):
            post(LayerDailyRecord.objects.create(date=D + timedelta(days=n), flock=self.w["flock"],
                                                 shed=self.w["shed_a"], mortality=1, culls=0), self.w["admin"])

    def report(self, name="layer_mortality_report", **query):
        return self.client.get(reverse(name), query)


class HeadingNameTests(ReportBase):
    def test_a_filtered_heading_names_what_was_chosen(self):
        farm, flock = self.w["farm"], self.w["flock"]
        shown = self.report(farm=farm.pk, flock=flock.pk).context["criteria"]
        self.assertIn(f"Farm: {farm.name}", shown)
        self.assertIn(f"Flock: {flock.name}", shown)
        for name in ("layer_flock_register_report", "layer_placement_report", "layer_population_report",
                     "layer_feed_report", "layer_weight_report", "layer_vaccination_due_report",
                     "layer_egg_production_report", "layer_egg_grading_report", "layer_egg_wastage_report",
                     "layer_egg_stock_report", "layer_sales_report"):
            self.assertIn(f"Farm: {farm.name}", self.report(name, farm=farm.pk).context["criteria"], name)

    def test_breed_status_and_customer_are_named_too(self):
        breed = self.w["breed"]
        shown = self.report("layer_flock_register_report", breed=breed.pk, status="active").context["criteria"]
        self.assertIn(f"Breed: {breed.name}", shown)
        self.assertIn("Status: Active", shown)
        customer = make_customer("Mandi Traders")
        self.assertIn("Customer: Mandi Traders",
                      self.report("layer_sales_report", customer=customer.pk).context["criteria"])

    def test_nothing_chosen_still_reads_all_and_an_unknown_id_names_nothing(self):
        self.assertIn("Farm: All", self.report().context["criteria"])
        self.assertIn("Farm: not available", self.report(farm=999999).context["criteria"])

    def test_the_phone_and_the_exports_get_the_same_heading(self):
        farm = self.w["farm"]
        data = self.report(farm=farm.pk, export="json").json()
        self.assertIn(f"Farm: {farm.name}", data["criteria"])


class WholeReportTests(ReportBase):
    def setUp(self):
        super().setUp()
        self.days(30)

    @mock.patch("layer.ui.REPORT_LIMIT", 20)             # too long to send together: pages, as before
    def test_every_page_shows_the_totals_for_all_rows(self):
        for page in (1, 2):
            resp = self.report(page=page)
            self.assertEqual(resp.context["rows"][-1][0], "Total", page)
            self.assertEqual(dict(resp.context["totals"])["Dead"], 30, page)
            self.assertContains(resp, "Totals for all 30 rows")
        self.assertEqual(len(self.report(page=1).context["rows"]), 26)        # 25 lines and the totals
        self.assertEqual(len(self.report(page=2).context["rows"]), 6)

    @mock.patch("layer.ui.REPORT_LIMIT", 20)
    def test_print_opens_every_row_on_one_page(self):
        screen = self.report()
        self.assertContains(screen, "print=all")
        self.assertContains(screen, "Only page 1 of 2 is shown")             # for the browser's own print command
        whole = self.report(print="all")
        self.assertEqual(len(whole.context["rows"]), 31)
        self.assertContains(whole, "window.print()")
        self.assertNotContains(whole, "page=2")

    def test_the_print_link_keeps_the_filters(self):
        html = self.report(farm=self.w["farm"].pk).content.decode()
        self.assertIn(f'href="?farm={self.w["farm"].pk}&amp;print=all"', html)

    def test_exports_and_the_phone_keep_every_row_with_the_totals_last(self):
        rows = self.report(export="json").json()["rows"]
        self.assertEqual((len(rows), rows[-1][0]), (31, "Total"))

    def test_a_report_without_totals_is_not_given_any(self):
        resp = self.report("layer_flock_register_report")
        self.assertEqual((resp.context["totals"], resp.context["has_total"]), ([], False))
        self.assertNotContains(resp, "Totals for all")


class OneFlockReportTests(ReportBase):
    def test_a_report_needing_a_flock_asks_for_one(self):
        for name in ("layer_flock_cost_ledger_report", "layer_weekly_cost_report", "layer_feed_plan_report"):
            resp = self.report(name)
            self.assertContains(resp, ">Choose a flock</option>", msg_prefix=name)
            self.assertContains(resp, "Choose a flock above, then press Run.", msg_prefix=name)
            self.assertNotContains(resp, ">All flocks</option>", msg_prefix=name)

    def test_the_others_still_offer_all_flocks(self):
        for name in ("layer_mortality_report", "layer_budget_report"):
            self.assertContains(self.report(name), ">All flocks</option>", msg_prefix=name)


class EquipmentHeadingTests(TestCase):
    def test_working_condition_and_active_have_their_own_headings(self):
        w = make_world()
        self.client.force_login(superuser("boss_eq"))
        LayerEquipment.objects.create(name="Fan 1", farm=w["farm"], equipment_type="fan")
        html = self.client.get(reverse("layer_equipment_list")).content.decode()
        head = html[html.index("<thead>", html.index("layer-register")):html.index("</thead>", html.index("<thead>", html.index("layer-register")))]
        self.assertEqual((head.count(">Condition<"), head.count(">Status<")), (1, 1))
        self.assertContains(self.client.get(reverse("layer_equipment_add")), "Condition")


class DeleteWordingTests(ReportBase):
    def test_it_names_only_what_the_entry_really_changed(self):
        self.days(1)
        record = LayerDailyRecord.objects.get()
        self.assertIn("Its effect on bird counts is reversed first", delete_note(record))
        html = self.client.get(reverse("layer_daily_record_detail", args=[record.pk])).content.decode()
        self.assertIn("Its effect on bird counts is reversed first", html)
        self.assertNotIn("bird-ledger and stock effects", html)

    def test_an_entry_that_moved_nothing_says_so(self):
        quiet = post(LayerDailyRecord.objects.create(date=D, flock=self.w["flock"], shed=self.w["shed_a"],
                                                     mortality=0, culls=0), self.w["admin"])
        self.assertIn("changed no bird counts, stock or accounts", delete_note(quiet))

    def test_an_entry_never_posted_promises_no_reversal(self):
        draft = LayerDailyRecord.objects.create(date=D, flock=self.w["flock"], shed=self.w["shed_a"],
                                                mortality=2, culls=0)
        draft.status = WorkflowDocument.SUBMITTED
        self.assertIn("has not been posted, so there is nothing to reverse", delete_note(draft))
        draft.status = WorkflowDocument.CANCELLED
        self.assertIn("reversed when it was cancelled", delete_note(draft))

    def test_a_closure_says_the_flock_is_reopened(self):
        closure = LayerFlockClosure(flock=self.w["flock"], date=D)
        closure.status = WorkflowDocument.POSTED
        self.assertIn("The flock is reopened", delete_note(closure))


class PhoneRecordTests(TestCase):
    def setUp(self):
        self.w = make_egg_world(housed_world())
        self.client.force_login(self.w["admin"])

    def detail(self, key, pk):
        resp = self.client.get(f"/api/v1/layer/docs/{key}/{pk}/")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()["data"]

    def test_each_value_is_sent_to_the_phone_once(self):
        rec = LayerDailyRecord.objects.create(date=D, flock=self.w["flock"], shed=self.w["shed_a"], mortality=8,
                                              culls=2, remarks="Hot afternoon")
        d = self.detail("daily_record", rec.pk)
        self.assertEqual(d["display"], {})
        labels = [label for label, _ in d["rows"]]
        self.assertEqual(len(labels), len(set(labels)), labels)
        self.assertEqual(labels[0], "Date")
        self.assertEqual(dict(d["rows"])["Date"], "10-Mar-2026")
        for needed in ("Flock", "Shed", "Mortality", "Culling", "Remarks"):
            self.assertIn(needed, labels)

    def test_the_values_that_fill_the_edit_form_are_unchanged(self):
        rec = LayerDailyRecord.objects.create(date=D, flock=self.w["flock"], shed=self.w["shed_a"], mortality=8, culls=2)
        values = self.detail("daily_record", rec.pk)["values"]
        self.assertEqual((values["mortality"], values["flock"]), (8, self.w["flock"].pk))

    def test_a_sales_order_still_names_its_grades(self):
        order = LayerSalesOrder.objects.create(date=D, farm=self.w["farm"], customer=make_customer())
        grade = self.w["grades"]["M"]
        LayerSalesOrderLine.objects.create(order=order, grade=grade, quantity=3000, rate="5.1000")
        rows = dict(self.detail("sales_order", order.pk)["rows"])
        self.assertEqual(rows[f"Grade {grade.code} - {grade.name}"], "3,000 eggs @ 5.1")

    def test_a_record_with_no_summary_of_its_own_keeps_its_values(self):
        from layer.tests.factories import make_receipt
        receipt = make_receipt(self.w)
        self.assertTrue(self.detail("chick_receipt", receipt.pk)["display"])
