"""Egg dispatch: the eggs leave before the sale; one bill accepts some and records the rest as returned or lost."""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from inventory.models import warehouse_item_stock
from layer import workflow
from layer.forms import LayerEggSaleForm
from layer.models import (LayerEggDispatch, LayerEggDispatchLine, LayerEggSale, LayerEggSaleLine, LayerEggSaleReturn,
                          LayerEggSaleShortfall, LayerFarmAccess, LayerHealthEvent, LayerPostingSettings,
                          LayerSalesOrder, LayerSalesOrderLine, LayerStockLink)
from layer.services import posting
from layer.tests.factories import make_chart, make_customer, make_world, plain_user, post, sales_world
from user.models import GroupTabPermission

DAY = date(2026, 5, 4)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.w = sales_world()                       # in store: S 300, M 1,500, L 1,300
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.s, self.m, self.l = (self.w["grades"][c] for c in "SML")

    def held(self, grade):
        return warehouse_item_stock(grade.item_id, self.w["egg_store"].pk)

    def dispatch(self, qty=None, day=DAY, order=None, posted=True, **kw):
        doc = LayerEggDispatch.objects.create(date=day, farm=self.w["farm"], customer=self.w["customer"],
                                              order=order, **kw)
        for grade, n in (qty or {self.m: 500}).items():
            LayerEggDispatchLine.objects.create(dispatch=doc, grade=grade, quantity=n)
        doc.recalculate()
        doc.save()
        return post(doc, self.admin) if posted else doc

    def bill(self, sent, billed, short=None, day=DAY, posted=True, **kw):
        sale = LayerEggSale.objects.create(date=day, farm=sent.farm, customer=sent.customer, dispatch=sent,
                                           order=sent.order, **kw)
        for grade, n in billed.items():
            LayerEggSaleLine.objects.create(sale=sale, grade=grade, quantity=n, rate=Decimal("5"))
        for grade, (returned, lost) in (short or {}).items():
            LayerEggSaleShortfall.objects.create(sale=sale, grade=grade, returned=returned, lost=lost)
        sale.recalculate()
        sale.save()
        return post(sale, self.admin) if posted else sale

    def order(self, qty=800):
        order = LayerSalesOrder.objects.create(date=DAY, farm=self.w["farm"], customer=self.w["customer"])
        LayerSalesOrderLine.objects.create(order=order, grade=self.m, quantity=qty, rate=Decimal("5.2"))
        order.recalculate()
        order.save()
        return post(order, self.admin)

    def left(self, order):
        return LayerSalesOrder.objects.get(pk=order.pk).balance_rows()[0]["balance"]


class Dispatching(Base):
    def test_posting_takes_the_eggs_out_of_the_store_and_posts_no_money(self):
        doc = self.dispatch({self.m: 500, self.l: 200}, vehicle="UP45 AB 1234")
        self.assertEqual((self.held(self.m), self.held(self.l)), (Decimal("1000"), Decimal("1100")))
        self.assertEqual((doc.total_eggs, doc.bill), (700, None))
        self.assertTrue(doc.dispatch_no.startswith("LED-"))
        self.assertIn("Dispatched 700 eggs", doc.narration)
        self.assertIn("UP45 AB 1234", doc.narration)
        self.assertFalse(posting.vouchers_for(doc).exists())

    def test_it_cannot_send_more_than_the_store_holds(self):
        with self.assertRaisesMessage(ValidationError, "Not enough stock"):
            self.dispatch({self.m: 1501})
        self.assertEqual(self.held(self.m), Decimal("1500"))

    def test_the_medication_hold_applies_when_the_eggs_leave(self):
        from layer.tests.factories import make_stock_world  # noqa: F401 - the vaccine is already in the store
        post(LayerHealthEvent.objects.create(date=date(2026, 3, 11), flock=self.w["flock"], shed=self.w["shed_a"],
                                             item=self.w["vaccine"], quantity=Decimal("1"), birds_treated=10,
                                             kind="vaccination", withdrawal_days=10), self.admin)
        with self.assertRaisesMessage(ValidationError, "must not be sent out"):
            self.dispatch(day=date(2026, 3, 12))
        doc = self.dispatch(day=date(2026, 3, 12), hold_override_reason="to the hatchery, not for eating")
        self.assertEqual(doc.status, "posted")
        sale = self.bill(doc, {self.m: 500}, day=date(2026, 3, 12))       # not asked again for the bill
        self.assertEqual(sale.status, "posted")

    def test_cancelling_an_unbilled_dispatch_puts_the_eggs_back(self):
        doc = self.dispatch()
        workflow.transition(doc, "cancel", self.admin, reason="vehicle did not leave")
        self.assertEqual(self.held(self.m), Decimal("1500"))


class Billing(Base):
    def test_billing_everything_moves_no_stock_again(self):
        doc = self.dispatch()
        sale = self.bill(doc, {self.m: 500})
        self.assertEqual(self.held(self.m), Decimal("1000"))
        self.assertFalse(sale.stock_links().exists())
        self.assertEqual((sale.total_eggs, sale.total_amount), (500, Decimal("2500.00")))
        self.assertIn(f"against dispatch {doc.dispatch_no}", sale.narration)
        self.assertEqual(doc.bill, sale)

    def test_what_is_not_accepted_comes_back_or_is_lost(self):
        doc = self.dispatch()
        sale = self.bill(doc, {self.m: 400}, {self.m: (80, 20)})
        self.assertEqual(self.held(self.m), Decimal("1080"))            # only the returned ones come back
        link = sale.stock_links().get()
        self.assertEqual((link.kind, link.quantity), (LayerStockLink.RECEIPT, Decimal("80")))
        self.assertEqual(link.rate, doc.issue_rate(self.m.item))        # at the value they left at
        self.assertEqual(sale.total_amount, Decimal("2000.00"))

    def test_every_dispatched_egg_must_be_accounted_for(self):
        doc = self.dispatch({self.m: 500, self.l: 100})
        for billed, short in (({self.m: 400, self.l: 100}, {}), ({self.m: 500}, {}),
                              ({self.m: 500, self.l: 100}, {self.m: (1, 0)})):
            sale = self.bill(doc, billed, short, posted=False)
            with self.assertRaisesMessage(ValidationError, "were dispatched"):
                post(sale, self.admin)
            LayerEggSale.objects.filter(pk=sale.pk).delete()
        self.assertEqual((self.held(self.m), self.held(self.l)), (Decimal("1000"), Decimal("1200")))

    def test_nothing_accepted_makes_a_nil_bill_that_closes_the_dispatch(self):
        doc = self.dispatch()
        sale = self.bill(doc, {}, {self.m: (450, 50)})
        self.assertEqual((sale.status, sale.total_eggs, sale.total_amount), ("posted", 0, Decimal("0")))
        self.assertEqual(self.held(self.m), Decimal("1450"))
        self.assertEqual(doc.bill, sale)

    def test_a_dispatch_gets_one_bill(self):
        doc = self.dispatch()
        first = self.bill(doc, {self.m: 500}, posted=False)
        second = LayerEggSale(date=DAY, farm=doc.farm, customer=doc.customer, dispatch=doc)
        with self.assertRaises(ValidationError) as caught:
            second.full_clean()
        self.assertIn("already has a bill", str(caught.exception))
        form = LayerEggSaleForm({"date": "2026-05-04", "farm": doc.farm_id, "customer": doc.customer_id,
                                 "dispatch": doc.pk, f"qty_{self.m.pk}": "500"}, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn("dispatch", form.errors)
        workflow.transition(post(first, self.admin), "cancel", self.admin, reason="wrong rate")
        self.assertEqual(self.bill(doc, {self.m: 500}).status, "posted")       # cancelled: it can be billed again

    def test_the_dispatch_cannot_be_cancelled_while_billed(self):
        doc = self.dispatch()
        sale = self.bill(doc, {self.m: 400}, {self.m: (100, 0)})
        with self.assertRaisesMessage(ValidationError, "Cancel or delete the bill first"):
            workflow.transition(doc, "cancel", self.admin, reason="no")
        with self.assertRaisesMessage(ValidationError, "Cancel or delete the bill first"):
            workflow.remove(doc, self.admin, "no")
        workflow.transition(sale, "cancel", self.admin, reason="no")
        self.assertEqual(self.held(self.m), Decimal("1000"))            # the returned eggs are out again
        workflow.transition(LayerEggDispatch.objects.get(pk=doc.pk), "cancel", self.admin, reason="no")
        self.assertEqual(self.held(self.m), Decimal("1500"))

    def test_a_posted_bill_can_be_corrected(self):
        doc = self.dispatch()
        sale = self.bill(doc, {self.m: 400}, {self.m: (100, 0)})

        def persist():
            sale.save()
            sale.lines.all().delete()
            sale.shortfalls.all().delete()
            LayerEggSaleLine.objects.create(sale=sale, grade=self.m, quantity=450, rate=Decimal("5"))
            LayerEggSaleShortfall.objects.create(sale=sale, grade=self.m, returned=20, lost=30)
            sale.recalculate()
            sale.save()

        workflow.amend(sale, self.admin, "recounted at the buyer", persist)
        self.assertEqual(self.held(self.m), Decimal("1020"))
        self.assertEqual(LayerEggSale.objects.get(pk=sale.pk).total_eggs, 450)

    def test_the_bill_must_match_its_dispatch(self):
        doc = self.dispatch()
        base = {"date": "2026-05-04", "farm": doc.farm_id, "customer": doc.customer_id, "dispatch": doc.pk,
                f"qty_{self.m.pk}": "500"}
        for change, field in (({"customer": make_customer().pk}, "customer"), ({"date": "2026-05-03"}, "date"),
                              ({f"qty_{self.m.pk}": "499"}, f"qty_{self.m.pk}")):
            form = LayerEggSaleForm({**base, **change}, user=self.admin)
            self.assertFalse(form.is_valid(), field)
            self.assertIn(field, form.errors)
        self.assertTrue(LayerEggSaleForm(base, user=self.admin).is_valid())

    def test_returned_and_lost_need_a_dispatch(self):
        form = LayerEggSaleForm({"date": "2026-05-04", "farm": self.w["farm"].pk,
                                 "customer": self.w["customer"].pk, f"qty_{self.m.pk}": "5",
                                 f"back_{self.m.pk}": "1"}, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn("only when billing a dispatch", str(form.non_field_errors()))

    def test_a_later_return_is_limited_to_what_was_billed(self):
        sale = self.bill(self.dispatch(), {self.m: 400}, {self.m: (100, 0)})
        from layer.forms import LayerEggSaleReturnForm
        form = LayerEggSaleReturnForm({"date": "2026-05-04", "sale": sale.pk, f"qty_{self.m.pk}": "401",
                                       "reason": "stale"}, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertFalse(LayerEggSaleReturn.objects.exists())

    def test_with_ledger_posting_on_only_the_accepted_eggs_are_charged(self):
        company = make_chart()
        from account.models import ChartOfAccount
        self.w["customer"].save()
        income = ChartOfAccount.objects.filter(company=company, parent__system_role="SALES",
                                               is_postable=True).order_by("code").first()
        cfg = LayerPostingSettings.get_solo()
        cfg.enabled, cfg.egg_sales_account = True, income
        cfg.save()
        sale = self.bill(self.dispatch(), {self.m: 400}, {self.m: (80, 20)})
        voucher = posting.vouchers_for(sale).get(status="Posted")
        self.assertEqual(voucher.total_debit, Decimal("2000"))

    def test_a_farm_switched_off_since_can_still_be_billed(self):
        doc = self.dispatch({self.s: 300, self.m: 1500, self.l: 1300})
        farm = self.w["farm"]
        farm.is_active = False
        farm.save()
        sale = self.bill(doc, {self.s: 300, self.m: 1500, self.l: 1300})
        self.assertEqual(sale.status, "posted")


class AgainstASalesOrder(Base):
    def test_dispatched_eggs_count_against_the_order_before_they_are_billed(self):
        order = self.order(800)
        doc = self.dispatch({self.m: 500}, order=order)
        self.assertEqual(self.left(order), 300)
        with self.assertRaisesMessage(ValidationError, "only 300 eggs are left"):
            self.dispatch({self.m: 301}, order=order)
        direct = LayerEggSale.objects.create(date=DAY, farm=self.w["farm"], customer=self.w["customer"], order=order)
        LayerEggSaleLine.objects.create(sale=direct, grade=self.m, quantity=301, rate=Decimal("5"))
        direct.recalculate()
        direct.save()
        with self.assertRaisesMessage(ValidationError, "only 300 eggs are left"):
            post(direct, self.admin)
        self.assertEqual(self.bill(doc, {self.m: 500}).status, "posted")     # billing it is not counted twice
        self.assertEqual(self.left(order), 300)

    def test_what_the_bill_does_not_accept_is_free_on_the_order_again(self):
        order = self.order(800)
        sale = self.bill(self.dispatch({self.m: 500}, order=order), {self.m: 450}, {self.m: (50, 0)})
        self.assertEqual(sale.order, order)
        self.assertEqual(self.left(order), 350)

    def test_an_order_with_a_dispatch_cannot_be_cancelled(self):
        order = self.order()
        self.dispatch(order=order)
        with self.assertRaisesMessage(ValidationError, "Cancel those dispatches first"):
            workflow.transition(order, "cancel", self.admin, reason="no")


class Screens(Base):
    def test_a_dispatch_is_entered_billed_and_printed_on_the_web(self):
        response = self.client.post(reverse("layer_egg_dispatch_add"), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{self.m.pk}": "500", "vehicle": "UP45", "then": "post"})
        self.assertEqual(response.status_code, 302)
        doc = LayerEggDispatch.objects.get()
        self.assertEqual((doc.status, doc.total_eggs), ("posted", 500))
        detail = self.client.get(reverse("layer_egg_dispatch_detail", args=[doc.pk]))
        self.assertContains(detail, "Make the bill")
        self.assertContains(self.client.get(reverse("layer_egg_dispatch_challan", args=[doc.pk])), "DELIVERY CHALLAN")
        self.assertContains(self.client.get(reverse("layer_egg_dispatch_list")), "Not billed")

        add = self.client.get(reverse("layer_egg_sale_add") + f"?dispatch={doc.pk}")
        form = add.context["form"]
        self.assertEqual((str(form["dispatch"].value()), form[f"qty_{self.m.pk}"].value()), (str(doc.pk), 500))
        self.assertContains(add, "data-dispatch-only")
        saved = self.client.post(reverse("layer_egg_sale_add"), {
            "date": "2026-05-04", "farm": doc.farm_id, "customer": doc.customer_id, "dispatch": doc.pk,
            f"qty_{self.m.pk}": "480", f"back_{self.m.pk}": "15", f"lost_{self.m.pk}": "5", "then": "post"})
        self.assertEqual(saved.status_code, 302, getattr(saved, "context", None) and saved.context["form"].errors)
        sale = LayerEggSale.objects.get()
        self.assertEqual((sale.status, sale.total_eggs, self.held(self.m)), ("posted", 480, Decimal("1015")))
        table = self.client.get(reverse("layer_egg_sale_detail", args=[sale.pk])).context["lines_table"]
        self.assertEqual(table["head"][1:4], ["Eggs", "Returned to store", "Broken or lost"])
        self.assertEqual([row[1:4] for row in table["rows"]], [[480, 15, 5]])
        challan = self.client.get(reverse("layer_egg_sale_challan", args=[sale.pk]))
        self.assertRedirects(challan, reverse("layer_egg_dispatch_challan", args=[doc.pk]),
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("layer_egg_dispatch_detail", args=[doc.pk])), sale.sale_no)

    def test_returned_and_lost_are_offered_only_for_the_grades_that_were_sent(self):
        doc = self.dispatch({self.m: 500, self.l: 100})

        def marked(form):
            return {g.pk for g in form.grades
                    if {"data-dispatched"} <= set(form.fields[f"back_{g.pk}"].widget.attrs)
                    and {"data-dispatched"} <= set(form.fields[f"lost_{g.pk}"].widget.attrs)}

        add = self.client.get(reverse("layer_egg_sale_add") + f"?dispatch={doc.pk}")
        self.assertEqual(marked(add.context["form"]), {self.m.pk, self.l.pk})
        self.assertContains(add, "data-dispatched")
        refused = LayerEggSaleForm({"date": "2026-05-04", "farm": doc.farm_id, "customer": doc.customer_id,
                                    "dispatch": str(doc.pk), f"qty_{self.m.pk}": "1"}, user=self.admin)
        self.assertEqual(marked(refused), {self.m.pk, self.l.pk})                   # still so when the form comes back
        sale = self.bill(doc, {self.m: 500, self.l: 100}, posted=False)
        edit = self.client.get(reverse("layer_egg_sale_edit", args=[sale.pk]))
        self.assertEqual(marked(edit.context["form"]), {self.m.pk, self.l.pk})      # and on the saved bill
        for value in ("", "abc", "999999"):
            self.assertEqual(marked(LayerEggSaleForm({"dispatch": value}, user=self.admin)), set(), value)
        self.assertEqual(marked(LayerEggSaleForm(user=self.admin)), set())

    def test_the_order_page_offers_a_dispatch_and_the_form_starts_from_its_balance(self):
        order = self.order(800)
        self.assertContains(self.client.get(reverse("layer_sales_order_detail", args=[order.pk])),
                            "Dispatch eggs for this order")
        form = self.client.get(reverse("layer_egg_dispatch_add") + f"?order={order.pk}").context["form"]
        self.assertEqual(form[f"qty_{self.m.pk}"].value(), 800)

    def test_the_narration_preview_names_the_eggs_before_saving(self):
        response = self.client.post(reverse("layer_narration_preview", args=["egg_dispatch"]), {
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{self.m.pk}": "120"})
        self.assertIn(f"Dispatched 120 eggs", response.json()["narration"])
        self.assertFalse(LayerEggDispatch.objects.exists())

    def test_someone_limited_to_another_farm_neither_sees_nor_bills_it(self):
        doc = self.dispatch()
        other = make_world()["farm"]
        group = Group.objects.create(name="Other farm")
        for tab in ("layer_egg_dispatch_list", "layer_egg_sale_list"):
            GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, can_add=True, can_edit=True)
        LayerFarmAccess.objects.create(group=group).farms.add(other)
        user = plain_user("other", [group])
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("layer_egg_dispatch_detail", args=[doc.pk])).status_code, 404)
        self.assertNotIn(doc, LayerEggSaleForm(user=user).fields["dispatch"].queryset)

    def test_the_phone_has_it_with_no_new_screen(self):
        manifest = self.client.get("/api/v1/layer/manifest").json()["data"]
        items = {i["key"]: i for s in manifest["sections"] for i in s["items"]}
        self.assertIn("egg_dispatch", items)
        self.assertIn(f"qty_{self.m.pk}", [f["name"] for f in items["egg_dispatch"]["fields"]])
        self.assertIn("dispatch", [f["name"] for f in items["egg_sale"]["fields"]])
        response = self.client.post("/api/v1/layer/docs/egg_dispatch/", data=json.dumps({
            "date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
            f"qty_{self.m.pk}": "60", "then": "post"}), content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.held(self.m), Decimal("1440"))
