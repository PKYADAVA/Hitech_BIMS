"""Phase 5: the flock cost ledger, cost per egg, revenue allocation and profit."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (LayerBirdSale, LayerEggCollection, LayerEggRate, LayerEggSale, LayerEggSaleLine,
                          LayerEggSaleReturn, LayerEggSaleReturnLine, LayerExpenseCategory,
                          LayerFeedConsumption, LayerFlock, LayerFlockExpense, LayerHealthEvent,
                          WorkflowDocument)
from layer.services import costing
from layer.tests.factories import (make_placement, make_receipt, plain_user, post, sales_world)

D = date(2026, 3, 10)
SALE_DAY = date(2026, 5, 4)


def expense(w, amount, day=D, name="Labour", flock=None, **kw):
    cat, _ = LayerExpenseCategory.objects.get_or_create(name=name)
    return post(LayerFlockExpense.objects.create(
        date=day, flock=flock or w["flock"], category=cat, amount=Decimal(str(amount)), **kw), w["admin"])


def feed(w, kg, day=D):
    return post(LayerFeedConsumption.objects.create(
        date=day, flock=w["flock"], shed=w["shed_a"], item=w["feed"], quantity_kg=kg), w["admin"])


def sell_eggs(w, qty, day=SALE_DAY):
    sale = LayerEggSale.objects.create(date=day, farm=w["farm"], customer=w["customer"])
    for code, n in qty.items():
        g = w["grades"][code]
        LayerEggSaleLine.objects.create(sale=sale, grade=g, quantity=n,
                                        rate=LayerEggRate.rate_for(g, w["customer"], day))
    sale.recalculate()
    sale.save()
    return post(sale, w["admin"])


class CostLedgerTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.flock = self.w["flock"]

    def _by_kind(self):
        return {k: sum(e["amount"] for e in costing.cost_entries(self.flock) if e["kind"] == k)
                for k in costing.KINDS}

    def test_the_chicks_cost_what_the_receipt_says_and_free_chicks_cost_nothing(self):
        self.assertEqual(self._by_kind()["Chicks"], Decimal("385000.00"))      # 10,000 paid-for x 38.50

    def test_feed_costs_what_the_stock_issue_valued_it_at(self):
        feed(self.w, 100)
        self.assertEqual(self._by_kind()["Feed"], Decimal("4000.00"))           # 100 kg at the store's 40.00

    def test_a_corrected_feed_document_counts_once_at_its_new_value(self):
        f = feed(self.w, 100)
        self.client.force_login(self.w["admin"])
        self.client.post(reverse("layer_feed_consumption_edit", args=[f.pk]), {
            "date": "2026-03-10", "flock": self.flock.pk, "shed": self.w["shed_a"].pk,
            "item": self.w["feed"].pk, "quantity_kg": "60", "amend_reason": "Weighed again"})
        self.assertEqual(self._by_kind()["Feed"], Decimal("2400.00"))
        self.assertEqual(len([e for e in costing.cost_entries(self.flock) if e["kind"] == "Feed"]), 1)

    def test_a_cancelled_document_is_not_a_cost(self):
        f = feed(self.w, 100)
        workflow.transition(f, "cancel", self.w["admin"], reason="Entered twice")
        self.assertEqual(self._by_kind()["Feed"], 0)

    def test_medicine_and_expenses_are_charged_under_their_own_heads(self):
        from layer.models import LayerVaccinationSchedule
        sched = LayerVaccinationSchedule.objects.create(name="ND", age_days=1, item=self.w["vaccine"])
        post(LayerHealthEvent.objects.create(date=D, flock=self.flock, shed=self.w["shed_a"], kind="vaccination",
                                             schedule=sched, item=self.w["vaccine"], quantity=5,
                                             birds_treated=100), self.w["admin"])
        expense(self.w, 1500, payee="Ram Lal")
        kinds = self._by_kind()
        self.assertGreater(kinds["Medicine"], 0)
        self.assertEqual(kinds["Other"], Decimal("1500"))

    def test_entries_come_oldest_first_and_can_be_limited_by_date(self):
        expense(self.w, 100, day=date(2026, 3, 12))
        expense(self.w, 200, day=date(2026, 3, 9))
        dates = [e["date"] for e in costing.cost_entries(self.flock)]
        self.assertEqual(dates, sorted(dates))
        late = costing.cost_entries(self.flock, start=date(2026, 3, 11))
        self.assertEqual([e["amount"] for e in late], [Decimal("100.00")])

    def test_a_draft_or_other_flocks_cost_is_not_charged(self):
        LayerFlockExpense.objects.create(date=D, flock=self.flock, amount=Decimal("999"),
                                         category=LayerExpenseCategory.objects.create(name="Misc"))
        self.assertEqual(self._by_kind()["Other"], 0)

    def test_a_closed_flock_can_still_take_a_late_bill(self):
        post(LayerBirdSale.objects.create(date=SALE_DAY, flock=self.flock, shed=self.w["shed_a"],
                                          customer=self.w["customer"], birds=6000, rate=Decimal("100")),
             self.w["admin"])
        from layer.models import LayerFlockClosure
        post(LayerFlockClosure.objects.create(date=SALE_DAY, flock=self.flock), self.w["admin"])
        self.flock.refresh_from_db()
        self.assertEqual(self.flock.status, LayerFlock.CLOSED)
        self.client.force_login(self.w["admin"])
        form = self.client.get(reverse("layer_flock_expense_add")).context["form"]
        self.assertIn(self.flock, list(form.fields["flock"].queryset))
        self.assertEqual(expense(self.w, 300, day=SALE_DAY).status, WorkflowDocument.POSTED)


class SummaryTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.flock = self.w["flock"]
        feed(self.w, 100)                                   # 4,000
        expense(self.w, 1000)                               # 1,000

    def test_totals_and_per_unit_costs(self):
        r = costing.summary(self.flock)
        self.assertEqual(r["cost"], Decimal("390000.00"))                      # 385,000 + 4,000 + 1,000
        self.assertEqual((r["housed"], r["laid"], r["gradeable"]), (6000, 3100, 3100))
        self.assertEqual(r["cost_per_bird"], Decimal("65.00"))                 # 390,000 / 6,000
        self.assertEqual(r["cost_per_egg"], Decimal("125.8065"))               # 390,000 / 3,100
        self.assertEqual(r["cost_per_dozen"], Decimal("1509.68"))

    def test_with_no_eggs_the_per_egg_figures_are_blank_not_a_division_error(self):
        fresh = sales_world()
        LayerEggCollection.objects.all().delete()
        r = costing.summary(fresh["flock"])
        self.assertIsNone(r["cost_per_egg"])
        self.assertIsNone(r["cost_per_dozen"])

    def test_spent_hens_are_the_flocks_own_revenue(self):
        post(LayerBirdSale.objects.create(date=SALE_DAY, flock=self.flock, shed=self.w["shed_a"],
                                          customer=self.w["customer"], birds=100, rate=Decimal("90")),
             self.w["admin"])
        r = costing.summary(self.flock)
        self.assertEqual((r["bird_revenue"], r["egg_revenue"]), (Decimal("9000.00"), Decimal("0.00")))
        self.assertEqual(r["profit"], Decimal("9000.00") - r["cost"])

    def test_a_single_flock_farm_takes_all_the_egg_revenue_less_returns(self):
        sale = sell_eggs(self.w, {"M": 500, "L": 200})                         # 3,700
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 5, 6), sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=self.w["grades"]["M"], quantity=50)
        ret.recalculate()
        ret.save()
        post(ret, self.w["admin"])                                              # -250
        self.assertEqual(costing.summary(self.flock)["egg_revenue"], Decimal("3450.00"))

    def test_the_cutoff_date_limits_the_figures(self):
        sell_eggs(self.w, {"M": 500})
        self.assertEqual(costing.summary(self.flock, end=date(2026, 4, 1))["egg_revenue"], Decimal("0.00"))
        self.assertEqual(costing.summary(self.flock, end=SALE_DAY)["egg_revenue"], Decimal("2500.00"))


class AllocationTests(TestCase):
    """Two flocks on one farm share the egg revenue by the eggs each had collected."""

    def setUp(self):
        self.w = sales_world()
        w = self.w
        self.b = LayerFlock.objects.create(name="F-B", farm=w["farm"], breed=w["breed"])
        wb = {**w, "flock": self.b}
        receipt = post(make_receipt(wb, qty=3000, free=0, dead=0), w["admin"])
        post(make_placement(wb, receipt, w["shed_b"], 3000), w["admin"])
        post(LayerEggCollection.objects.create(date=D, flock=self.b, shed=w["shed_b"], round=w["morning"],
                                               good=1000), w["admin"])      # 1,000 gradeable vs flock A's 3,100

    def test_the_sale_is_split_by_gradeable_eggs_collected(self):
        # grading B's eggs is not needed for the split; sell what A graded
        sell_eggs(self.w, {"M": 500, "L": 200})                                 # 3,700
        a = costing.egg_revenue(self.w["flock"])
        b = costing.egg_revenue(self.b)
        self.assertEqual(a, Decimal("2797.56"))                                 # 3,700 x 3,100 / 4,100
        self.assertEqual(b, Decimal("902.44"))
        self.assertAlmostEqual(float(a + b), 3700.0, places=2)

    def test_only_eggs_collected_by_the_sale_date_count(self):
        late = post(LayerEggCollection.objects.create(date=date(2026, 6, 1), flock=self.b, shed=self.w["shed_b"],
                                                      round=self.w["morning"], good=2000), self.w["admin"])
        self.assertEqual(late.status, WorkflowDocument.POSTED)
        sell_eggs(self.w, {"M": 500, "L": 200})                                 # sold 4-May: June eggs excluded
        self.assertEqual(costing.egg_revenue(self.w["flock"]), Decimal("2797.56"))

    def test_a_flock_with_no_collections_gets_none(self):
        quiet = LayerFlock.objects.create(name="F-Quiet", farm=self.w["farm"], breed=self.w["breed"])
        sell_eggs(self.w, {"M": 500})
        self.assertEqual(costing.egg_revenue(quiet), Decimal("0.00"))


class WeeklyTests(TestCase):
    def setUp(self):
        self.w = sales_world()                               # eggs on Tue 10 March 2026
        self.flock = self.w["flock"]

    def test_weeks_start_on_monday_and_leave_the_chicks_out(self):
        feed(self.w, 100, day=date(2026, 3, 11))
        expense(self.w, 1000, day=date(2026, 3, 13))
        expense(self.w, 500, day=date(2026, 3, 17))
        weeks = costing.weekly(self.flock)
        self.assertEqual([w["start"] for w in weeks], [date(2026, 3, 9), date(2026, 3, 16)])
        first, second = weeks
        self.assertEqual((first["eggs"], first["feed_kg"], first["cost"]), (3100, Decimal("100"), Decimal("5000.00")))
        self.assertEqual(first["per_egg"], Decimal("1.6129"))                   # 5,000 / 3,100
        self.assertEqual(first["feed_per_egg_g"], Decimal("32.3"))
        self.assertEqual((second["eggs"], second["cost"], second["per_egg"]), (0, Decimal("500.00"), None))


class ScreenTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        feed(self.w, 100)
        expense(self.w, 1000)
        sell_eggs(self.w, {"M": 500})

    def test_every_new_page_renders(self):
        flock = self.w["flock"].pk
        for name in ("layer_expense_category_list", "layer_flock_expense_list", "layer_flock_expense_add",
                     "layer_expense_category_add", "layer_flock_cost_ledger_report",
                     "layer_flock_profit_report", "layer_weekly_cost_report"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        for name in ("layer_flock_cost_ledger_report", "layer_weekly_cost_report"):
            self.assertEqual(self.client.get(reverse(name), {"flock": flock}).status_code, 200, name)
        exp = LayerFlockExpense.objects.get()
        self.assertEqual(self.client.get(reverse("layer_flock_expense_detail", args=[exp.pk])).status_code, 200)

    def test_the_cost_ledger_lists_each_cost_with_a_running_total(self):
        rows = self.client.get(reverse("layer_flock_cost_ledger_report"),
                               {"flock": self.w["flock"].pk}).context["rows"]
        self.assertEqual([r[1] for r in rows[:-1]], ["Chicks", "Feed", "Other"])
        self.assertEqual(rows[-1][0], "Total")
        self.assertEqual(rows[-1][4], "3,90,000.00")
        self.assertEqual(rows[-2][5], "3,90,000.00")

    def test_the_profitability_report_totals_and_exports(self):
        resp = self.client.get(reverse("layer_flock_profit_report"))
        total = [r for r in resp.context["rows"] if r[0] == "Total"][0]
        self.assertEqual((total[7], total[11], total[12]), ("3,90,000.00", "2,500.00", "-3,87,500.00"))
        self.assertContains(resp, "allocation")
        self.assertEqual(self.client.get(reverse("layer_flock_profit_report"), {"export": "excel"}).status_code, 200)

    def test_the_flock_page_carries_the_costing_panel(self):
        html = self.client.get(reverse("layer_flock_detail", args=[self.w["flock"].pk])).content.decode()
        self.assertIn("Costing and profit", html)
        self.assertIn("390000.00", html.replace(",", ""))

    def test_the_flock_page_is_quiet_when_nothing_has_been_costed(self):
        empty = LayerFlock.objects.create(name="EMPTY", farm=self.w["farm"], breed=self.w["breed"])
        html = self.client.get(reverse("layer_flock_detail", args=[empty.pk])).content.decode()
        self.assertNotIn("Costing and profit", html)

    def test_a_posted_expense_can_be_corrected_and_the_cost_follows(self):
        exp = LayerFlockExpense.objects.get()
        self.client.post(reverse("layer_flock_expense_edit", args=[exp.pk]), {
            "date": "2026-03-10", "flock": self.w["flock"].pk, "category": exp.category_id, "amount": "1800",
            "amend_reason": "Bill was 1,800"})
        self.assertEqual(costing.summary(self.w["flock"])["by_kind"]["Other"], Decimal("1800.00"))

    def test_the_expense_form_posts_in_one_step(self):
        cat = LayerExpenseCategory.objects.get()
        self.client.post(reverse("layer_flock_expense_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "category": cat.pk, "amount": "250",
            "payee": "Bill 77", "then": "post"})
        new = LayerFlockExpense.objects.get(date=date(2026, 3, 11))
        self.assertEqual(new.status, WorkflowDocument.POSTED)
        self.assertIn("Bill 77", new.narration)

    def test_other_units_do_not_see_the_costing(self):
        from layer.models import LayerBranchAccess
        from layer.tests.factories import make_branch
        from user.models import GroupTabPermission
        group = Group.objects.create(name="Elsewhere")
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch("Other Unit"))
        for tab in ("layer_flock_profit_report", "layer_flock_cost_ledger_report", "layer_flock_expense_list"):
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, can_print=True)
        self.client.force_login(plain_user("outsider", [group]))
        self.assertEqual(list(self.client.get(reverse("layer_flock_profit_report")).context["rows"]), [])
        self.assertEqual(list(self.client.get(reverse("layer_flock_cost_ledger_report"),
                                              {"flock": self.w["flock"].pk}).context["rows"]), [])
        exp = LayerFlockExpense.objects.get()
        self.assertEqual(self.client.get(reverse("layer_flock_expense_detail", args=[exp.pk])).status_code, 404)
