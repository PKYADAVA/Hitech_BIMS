"""The figures on the Chick Receipt and Placement forms. Where a preview says an entry cannot be posted or
saved, it must be refused, and only then."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from layer import workflow
from layer.models import LayerChickReceipt, LayerFlock, LayerPlacement
from layer.tests.factories import post
from layer.tests.test_day_context import DAY, Base


def posts(row, user):
    try:
        workflow.transition(workflow.transition(row, "submit", user), "post", user)
    except ValidationError:
        return False
    return True


class ReceiptTests(Base):
    def strip(self, pk=None, **fields):
        body = {"supplier": self.w["supplier"].pk, "qty_received": "1000", "free_qty": "50",
                "initial_mortality": "10", "rate": "40", "hatch_date": "2026-03-09", **fields}
        return self.ask(pk=pk, key="chick_receipt", **body).get("context")

    def test_live_birds_amount_cost_and_age(self):
        got = self.strip()
        shown = self.items(got)
        self.assertEqual(got["title"], f"{self.w['flock'].name} ({self.w['breed'].name}), {self.w['farm'].name}")
        self.assertEqual((shown["Live birds"], shown["Lost on arrival"], shown["Age on arrival"]),
                         ("1,040", "0.95%", "2 days"))
        self.assertEqual((shown["Amount (chargeable birds x rate)"], shown["Cost per live bird"]),
                         ("40,000.00", "38.46"))
        self.assertEqual(got["notes"], [])

    def test_the_earlier_receipt_of_this_flock_is_named(self):
        self.assertEqual(self.items(self.strip())["Earlier receipts for this flock"], "1 (10,050 live birds)")

    def test_more_dead_than_received_is_said_exactly_when_it_is_refused(self):
        for dead, ok in (("1050", True), ("1051", False)):
            with self.subTest(dead=dead):
                got = self.strip(initial_mortality=dead)
                self.assertEqual("Lost on arrival" in self.items(got), ok)       # no 190% of the birds received
                bad = [n["text"] for n in got["notes"] if n["problem"]]
                self.assertEqual(not [t for t in bad if "cannot be more than" in t], ok)
                row = LayerChickReceipt(date=DAY, flock=self.w["flock"], supplier=self.w["supplier"],
                                        qty_received=1000, free_qty=50, initial_mortality=int(dead), rate=40)
                try:
                    row.clean()
                    refused = False
                except ValidationError:
                    refused = True
                self.assertEqual(refused, not ok)

    def test_no_live_birds_is_said_exactly_when_posting_refuses(self):
        for dead, ok in (("9", True), ("10", False)):
            with self.subTest(dead=dead):
                bad = [n for n in self.strip(qty_received="10", free_qty="0", initial_mortality=dead)["notes"]
                       if n["problem"]]
                self.assertEqual(not bad, ok)
                row = LayerChickReceipt.objects.create(date=DAY, flock=self.w["flock"], supplier=self.w["supplier"],
                                                       qty_received=10, initial_mortality=int(dead), rate=40)
                self.assertEqual(posts(row, self.admin), ok)

    def test_a_hatch_date_after_the_receipt_is_said_exactly_when_it_is_refused(self):
        for hatched, ok in (("2026-03-11", True), ("2026-03-12", False)):
            with self.subTest(hatched=hatched):
                bad = [n for n in self.strip(hatch_date=hatched)["notes"] if n["problem"]]
                self.assertEqual(not bad, ok)

    def test_a_saved_receipt_shows_what_is_placed_and_left(self):
        receipt = LayerChickReceipt.objects.filter(flock=self.w["flock"]).get()
        shown = self.items(self.strip(pk=receipt.pk, qty_received="10000", free_qty="100", initial_mortality="50"))
        self.assertEqual((shown["Live birds"], shown["Already placed"], shown["Left to place"]),
                         ("10,050", "6,000", "4,050"))
        self.assertNotIn("Earlier receipts for this flock", shown)         # not counted against itself

    def test_a_saved_receipt_cut_below_what_is_placed_says_so(self):
        receipt = LayerChickReceipt.objects.filter(flock=self.w["flock"]).get()
        got = self.strip(pk=receipt.pk, qty_received="5000", free_qty="0", initial_mortality="0")
        self.assertIn("6,000 of these birds are already placed", " ".join(n["text"] for n in got["notes"]))

    def test_the_figures_sit_above_the_rate(self):
        html = self.client.get(reverse("layer_chick_receipt_add")).content.decode()
        self.assertLess(html.index('id="layer-context-box"'), html.index('id="id_rate"'))
        self.assertLess(html.index('id="id_initial_mortality"'), html.index('id="layer-context-box"'))


class PlacementTests(Base):
    def setUp(self):
        super().setUp()
        self.receipt = LayerChickReceipt.objects.filter(flock=self.w["flock"]).get()          # 10,050 live, 6,000 placed

    def strip(self, pk=None, quantity="1000", **fields):
        body = {"kind": "receipt", "receipt": self.receipt.pk, "shed": self.w["shed_b"].pk, "quantity": quantity,
                **fields}
        return self.ask(pk=pk, key="placement", **body).get("context")

    def side(self, got, number):
        return {label: value for label, value, _ in got["groups"][number]["items"]}

    def bad(self, got):
        return [n["text"] for n in got["notes"] if n["problem"]]

    def make(self, quantity, shed=None):
        return LayerPlacement.objects.create(date=DAY, flock=self.w["flock"], kind="receipt", receipt=self.receipt,
                                             shed=shed or self.w["shed_b"], quantity=quantity)

    def test_the_receipt_beside_the_shed_before_and_after(self):
        got = self.strip()
        self.assertEqual([g["title"].split(",")[0] for g in got["groups"]],
                         [f"From receipt {self.receipt.receipt_no}", "Into Shed B"])
        left = self.side(got, 0)
        self.assertEqual((left["Live birds on the receipt"], left["Placed or waiting"], left["Left to place"],
                          left["Left after this placement"]), ("10,050", "6,000", "4,050", "3,050"))
        shed = self.side(got, 1)
        self.assertEqual((shed["Birds there now, all flocks"], shed["After this placement"], shed["Capacity"],
                          shed["Room left"]), ("0", "1,000", "8,000", "7,000"))
        self.assertEqual(self.bad(got), [])
        self.assertEqual(self.items(got)["Birds housed so far"], "6,000")

    def test_more_than_the_receipt_has_left_is_said_exactly_when_it_is_refused(self):
        for quantity, ok in ((4051, False), (4050, True)):
            with self.subTest(quantity=quantity):
                self.assertEqual(not self.bad(self.strip(quantity=str(quantity))), ok)
                row = self.make(quantity)
                self.assertEqual(posts(row, self.admin), ok)
                if not ok:
                    row.delete()                      # a refused entry stays submitted and would count as waiting

    def test_the_form_refuses_what_the_preview_refuses(self):
        self.client.force_login(self.admin)
        body = {"date": DAY.isoformat(), "flock": self.w["flock"].pk, "kind": "receipt", "receipt": self.receipt.pk,
                "shed": self.w["shed_b"].pk, "quantity": "4051"}
        reply = self.client.post(reverse("layer_placement_add"), body)
        self.assertContains(reply, "Only 4,050 birds of")
        self.assertFalse(LayerPlacement.objects.filter(quantity=4051).exists())

    def test_too_little_room_is_said_exactly_when_posting_refuses(self):
        self.w["shed_b"].capacity = 500
        self.w["shed_b"].save()
        for quantity, ok in ((501, False), (500, True)):
            with self.subTest(quantity=quantity):
                self.assertEqual(not self.bad(self.strip(quantity=str(quantity))), ok)
                row = self.make(quantity)
                self.assertEqual(posts(row, self.admin), ok)
                if not ok:
                    row.delete()

    def test_other_flocks_birds_count_against_the_room(self):
        self.w["shed_a"].capacity = 6500
        self.w["shed_a"].save()
        got = self.strip(shed=self.w["shed_a"].pk, quantity="500")
        self.assertEqual(self.bad(got), [])
        self.assertTrue(self.bad(self.strip(shed=self.w["shed_a"].pk, quantity="501")))

    def test_correcting_a_posted_placement_does_not_count_it_against_itself(self):
        made = self.make(4050)
        self.assertTrue(posts(made, self.admin))
        got = self.strip(pk=made.pk, quantity="4050")
        self.assertEqual(self.bad(got), [])
        self.assertEqual((self.side(got, 0)["Left to place"], self.side(got, 1)["Birds there now, all flocks"]),
                         ("4,050", "0"))

    def test_an_opening_balance_has_only_the_shed_side(self):
        opening = LayerFlock.objects.create(name="OPEN-1", farm=self.w["farm"], breed=self.w["breed"],
                                            is_opening_balance=True, hatch_date=DAY.replace(month=1))
        got = self.ask(key="placement", flock=opening.pk, kind="opening", shed=self.w["shed_b"].pk,
                       quantity="2000").get("context")
        self.assertEqual(got["title"], "OPEN-1: placing birds (opening balance)")
        self.assertEqual(len(got["groups"]), 1)
        self.assertEqual(self.side(got, 0)["After this placement"], "2,000")
        self.assertEqual(self.items(got)["Age"], "8 weeks")

    def test_the_figures_sit_above_the_number_placed(self):
        html = self.client.get(reverse("layer_placement_add")).content.decode()
        self.assertLess(html.index('id="layer-context-box"'), html.index('id="id_quantity"'))
        self.assertLess(html.index('id="id_shed"'), html.index('id="layer-context-box"'))
