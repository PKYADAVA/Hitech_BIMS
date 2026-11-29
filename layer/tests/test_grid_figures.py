"""The figures beside the grade rows. What matters is that they agree with what saving and posting then do."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.urls import reverse

from layer.forms import LayerEggSaleForm, LayerStockVerificationForm
from layer.models import (LayerEggRate, LayerEggSale, LayerEggSaleLine, LayerEggSaleReturn,
                          LayerEggSaleReturnLine, LayerStockSettings, WorkflowDocument)
from layer.services import figures
from layer.tests.factories import make_customer, plain_user, post
from layer.tests.test_egg_dispatch import Base as DispatchBase
from user.models import GroupTabPermission

DAY = date(2026, 3, 11)           # the eggs were graded into the store on the 10th


class FiguresBase(DispatchBase):
    """In store: S 300, M 1,500, L 1,300. General rates 3 / 5 / 6."""

    def ask(self, key, pk=None, **fields):
        body = {"date": DAY.isoformat(), "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
                "freight_type": "paid_by_customer", "freight_amount": "0", **fields}
        url = reverse("layer_narration_preview", args=[key]) + (f"?pk={pk}" if pk else "")
        resp = self.client.post(url, body)
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json().get("figures")

    def row(self, got, grade):
        return got["rows"][str(grade.pk)]

    def summary(self, got):
        return {label: value for label, value, _ in got["summary"]}

    def flagged(self, got):
        return [label for label, _, problem in got["summary"] if problem]

    def sale(self, qty, day=DAY, posted=True, **kw):
        sale = LayerEggSale.objects.create(date=day, farm=self.w["farm"], customer=self.w["customer"], **kw)
        for grade, n in qty.items():
            LayerEggSaleLine.objects.create(sale=sale, grade=grade, quantity=n, rate=Decimal("5"))
        sale.recalculate()
        sale.save()
        return post(sale, self.admin) if posted else sale


class StockFigureTests(FiguresBase):
    def test_the_stock_shown_is_exactly_what_posting_accepts(self):
        got = self.ask("egg_sale", **{f"qty_{self.m.pk}": "1500"})
        self.assertEqual((self.row(got, self.m)["stock"], self.row(got, self.m)["over"]), ("1,500", {}))
        over = self.ask("egg_sale", **{f"qty_{self.m.pk}": "1501"})
        self.assertEqual(self.row(over, self.m)["over"], {"stock": "not enough"})
        with self.assertRaisesMessage(ValidationError, "Not enough stock"):
            self.sale({self.m: 1501})
        self.sale({self.m: 1500})                                      # the figure itself goes through

    def test_before_the_eggs_came_in_there_were_none(self):
        got = self.ask("egg_sale", date="2026-03-09", **{f"qty_{self.m.pk}": "1"})
        self.assertEqual(self.row(got, self.m)["stock"], "0")
        self.assertIn("stock", self.row(got, self.m)["over"])

    def test_correcting_a_posted_sale_counts_its_own_eggs_back(self):
        sale = self.sale({self.m: 1000})
        fresh = self.ask("egg_sale", **{f"qty_{self.m.pk}": "1"})
        self.assertEqual(self.row(fresh, self.m)["stock"], "500")
        own = self.ask("egg_sale", pk=sale.pk, **{f"qty_{self.m.pk}": "1500"})
        self.assertEqual((self.row(own, self.m)["stock"], self.row(own, self.m)["over"]), ("1,500", {}))

    def test_an_order_shows_stock_but_takes_none(self):
        got = self.ask("sales_order", **{f"qty_{self.m.pk}": "9000"})
        self.assertEqual((self.row(got, self.m)["stock"], self.row(got, self.m)["over"]), ("1,500", {}))

    def test_a_transfer_is_measured_against_the_sending_farm(self):
        got = self.ask("egg_transfer", from_farm=self.w["farm"].pk, ungraded_qty="5", **{f"qty_{self.l.pk}": "1301"})
        self.assertEqual(self.row(got, self.l)["stock"], "1,300")
        self.assertIn("stock", self.row(got, self.l)["over"])
        self.assertEqual(self.summary(got)["Eggs to move"], "1,306")
        self.assertIn("Ungraded in stock", self.flagged(got))          # everything was graded: none ungraded

    def test_grading_flags_eggs_not_accounted_for_as_posting_would(self):
        fields = {"ungraded_used": "100", "wastage": "5", f"grade_{self.m.pk}": "90"}
        got = self.ask("egg_grading", **fields)
        self.assertEqual((self.summary(got)["Graded"], self.summary(got)["Unaccounted"]), ("90", "5"))
        self.assertIn("Unaccounted", self.flagged(got))
        settled = self.ask("egg_grading", **{**fields, f"grade_{self.m.pk}": "95"})
        self.assertNotIn("Unaccounted", self.flagged(settled))


class MoneyFigureTests(FiguresBase):
    def test_amounts_and_totals_are_the_ones_the_saved_sale_gets(self):
        typed = {f"qty_{self.m.pk}": "333", f"tax_{self.m.pk}": "5", f"qty_{self.l.pk}": "7",
                 f"rate_{self.l.pk}": "6.1234", "freight_type": "include_in_bill", "freight_amount": "50"}
        got = self.ask("egg_sale", **typed)
        form = LayerEggSaleForm({"date": DAY.isoformat(), "farm": self.w["farm"].pk,
                                 "customer": self.w["customer"].pk, **typed}, user=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        sale = form.save()
        form.save_related(sale)
        lines = {line.grade_id: line for line in sale.lines.all()}
        for grade in (self.m, self.l):
            self.assertEqual(self.row(got, grade)["amount"], f"{lines[grade.pk].amount:,.2f}")
        shown = self.summary(got)
        self.assertEqual((shown["Eggs"], shown["Before tax"], shown["Tax"], shown["Freight"], shown["Total"]),
                         (f"{sale.total_eggs:,}", f"{sale.taxable_amount:,.2f}", f"{sale.tax_amount:,.2f}",
                          "50.00", f"{sale.total_amount:,.2f}"))

    def test_the_rate_beside_a_blank_box_is_the_one_that_will_be_billed(self):
        LayerEggRate.objects.create(grade=self.m, customer=self.w["customer"], effective_from=date(2026, 1, 1),
                                    rate_per_egg=Decimal("5.5"))
        own = self.ask("egg_sale", **{f"qty_{self.m.pk}": "10"})
        self.assertEqual((self.row(own, self.m)["rate"], self.row(own, self.m)["amount"]), ("5.5000", "55.00"))
        other = self.ask("egg_sale", customer=make_customer().pk, **{f"qty_{self.m.pk}": "10"})
        self.assertEqual(self.row(other, self.m)["rate"], "5.0000")
        self.assertEqual(self.row(own, self.s)["rate"], "3.0000")      # shown before anything is typed

    def test_a_grade_with_no_rate_says_so_instead_of_billing_nothing(self):
        LayerEggRate.objects.filter(grade=self.m).delete()
        got = self.ask("egg_sale", **{f"qty_{self.m.pk}": "10"})
        self.assertEqual((self.row(got, self.m)["rate"], self.row(got, self.m)["amount"]), ("", "no rate"))

    def test_a_box_that_is_not_a_number_or_below_nothing_is_left_out_not_counted(self):
        got = self.ask("egg_sale", **{f"qty_{self.m.pk}": "-5", f"qty_{self.l.pk}": "abc"})
        self.assertEqual(got["summary"], [])
        self.assertNotIn("amount", self.row(got, self.m))

    def test_nothing_typed_gives_no_totals(self):
        for key in ("egg_sale", "sales_order", "egg_dispatch", "egg_sale_return", "egg_transfer"):
            self.assertEqual([row for row in self.ask(key)["summary"] if row[0] in ("Eggs", "Total", "Credit")], [], key)
        self.assertIsNotNone(self.ask("egg_grading"))


class LimitFigureTests(FiguresBase):
    def test_what_is_left_on_an_order_is_what_posting_allows(self):
        order = self.order(800)
        self.dispatch({self.m: 300}, order=order)
        got = self.ask("egg_dispatch", order=order.pk, **{f"qty_{self.m.pk}": "501"})
        self.assertEqual(self.row(got, self.m)["pending"], "500")
        self.assertEqual(self.row(got, self.m)["over"], {"pending": "more than is left"})
        self.assertEqual(self.row(got, self.l)["pending"], "-")
        with self.assertRaisesMessage(ValidationError, "only 500 eggs are left"):
            self.dispatch({self.m: 501}, order=order)
        self.dispatch({self.m: 500}, order=order)

    def test_billing_a_dispatch_is_measured_against_what_was_sent(self):
        sent = self.dispatch({self.m: 500})
        got = self.ask("egg_sale", dispatch=sent.pk,
                       **{f"qty_{self.m.pk}": "480", f"back_{self.m.pk}": "15", f"lost_{self.m.pk}": "5"})
        self.assertEqual(got["titles"], {"stock": "Dispatched"})
        self.assertEqual((self.row(got, self.m)["stock"], self.row(got, self.m)["over"]), ("500", {}))
        too_much = self.ask("egg_sale", dispatch=sent.pk,
                            **{f"qty_{self.m.pk}": "500", f"back_{self.m.pk}": "1"})
        self.assertEqual(self.row(too_much, self.m)["over"], {"stock": "more than was sent"})

    def test_a_return_shows_what_may_still_come_back_and_credits_as_saved(self):
        sale = self.sale({self.m: 100})
        LayerEggSaleLine.objects.filter(sale=sale).update(tax_percent=Decimal("5"))
        first = LayerEggSaleReturn.objects.create(date=DAY, sale=sale)
        LayerEggSaleReturnLine.objects.create(sale_return=first, grade=self.m, quantity=30)
        got = self.ask("egg_sale_return", sale=sale.pk, **{f"qty_{self.m.pk}": "71"})
        self.assertEqual((self.row(got, self.m)["left"], self.row(got, self.m)["over"]), ("70", {"left": "too many"}))
        within = self.ask("egg_sale_return", sale=sale.pk, **{f"qty_{self.m.pk}": "70"})
        self.assertEqual(self.row(within, self.m)["over"], {})
        second = LayerEggSaleReturn.objects.create(date=DAY, sale=sale)
        line = LayerEggSaleReturnLine.objects.create(sale_return=second, grade=self.m, quantity=70)
        second.recalculate()
        self.assertEqual(self.row(within, self.m)["amount"], f"{line.amount:,.2f}")
        self.assertEqual((self.summary(within)["Tax"], self.summary(within)["Credit"]),
                         (f"{second.tax_amount:,.2f}", f"{second.total_amount:,.2f}"))


class WhoSeesTheFiguresTests(FiguresBase):
    def person(self, name, *actions, dashboard=True):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code="layer_egg_sale_list",
                                          **{f"can_{a}": True for a in actions})
        if dashboard:      # the preview's address is guarded under the dashboard tab (layer.registry)
            GroupTabPermission.objects.create(group=group, tab_code="layer_dashboard", can_view=True)
        user = plain_user(name, [group])
        cache.clear()
        self.client.force_login(user)
        return user

    def test_seeing_the_register_is_not_enough_to_be_shown_stock_and_rates(self):
        self.person("viewer", "view")
        self.assertIsNone(self.ask("egg_sale", **{f"qty_{self.m.pk}": "1"}))

    def test_someone_who_may_add_is_shown_them(self):
        self.person("seller", "view", "add")
        self.assertEqual(self.row(self.ask("egg_sale"), self.m)["stock"], "1,500")

    def test_without_the_dashboard_right_there_is_no_preview_at_all(self):
        """As it already was for the narration: nothing here widens who may ask."""
        self.person("no_dashboard", "view", "add", dashboard=False)
        resp = self.client.post(reverse("layer_narration_preview", args=["egg_sale"]), {"date": DAY.isoformat()},
                                HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(resp.status_code, 403)

    def test_a_farm_that_is_not_offered_tells_nothing(self):
        got = self.ask("egg_sale", farm="999999", **{f"qty_{self.m.pk}": "1"})
        self.assertNotIn("stock", self.row(got, self.m))

    def test_a_form_without_figures_sends_none_and_the_page_carries_the_columns(self):
        self.assertIsNone(figures.grid_figures(LayerStockVerificationForm(user=self.admin)))
        html = self.client.get(reverse("layer_egg_sale_add")).content.decode()
        for key in ("stock", "pending", "amount"):
            self.assertIn(f'data-fig="{key}"', html)
        count_page = self.client.get(reverse("layer_stock_verification_add")).content.decode()
        for key in ("stock", "pending", "left", "amount"):
            self.assertNotIn(f'data-fig="{key}"', count_page)

    def test_a_fault_in_the_figures_leaves_the_narration_working(self):
        from unittest import mock
        with mock.patch("layer.views.figures.grid_figures", side_effect=RuntimeError("boom")):
            resp = self.client.post(reverse("layer_narration_preview", args=["egg_grading"]),
                                    {"date": DAY.isoformat(), "farm": self.w["farm"].pk})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("narration", resp.json())
        self.assertNotIn("figures", resp.json())
