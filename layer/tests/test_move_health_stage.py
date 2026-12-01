"""Bird Transfer's two sides, the Vaccination and Medicine form's parts and figures, and the flock page's stage
line. Where a preview says an entry cannot be posted, posting must refuse it, and only then."""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from inventory.models import UnitOfMeasurement

from layer import workflow
from layer.models import (LayerBirdSale, LayerBirdTransfer, LayerFlock, LayerFlockClosure, LayerHealthEvent,
                          LayerVaccinationSchedule)
from layer.tests.factories import make_customer, make_receipt, make_world, post
from layer.tests.test_day_context import DAY, Base


def posts(row, user):
    try:
        workflow.transition(workflow.transition(row, "submit", user), "post", user)
    except ValidationError:
        return False
    return True


class TransferTests(Base):
    def strip(self, pk=None, quantity="500", **fields):
        body = {"from_shed": self.w["shed_a"].pk, "to_shed": self.w["shed_b"].pk, "to_flock": "",
                "quantity": quantity, "dead_in_transit": "0", "reason": "", **fields}
        return self.ask(pk=pk, key="bird_transfer", shed="", **body).get("context")

    def side(self, got, number):
        return {label: value for label, value, _ in got["groups"][number]["items"]}

    def bad(self, got):
        return [n["text"] for n in got["notes"] if n["problem"]]

    def make(self, quantity):
        return LayerBirdTransfer.objects.create(date=DAY, flock=self.w["flock"], from_shed=self.w["shed_a"],
                                                to_shed=self.w["shed_b"], quantity=quantity)

    def test_both_sheds_before_and_after(self):
        got = self.strip()
        self.assertEqual([g["title"].split(",")[0] for g in got["groups"]], ["From Shed A", "To Shed B"])
        self.assertEqual(self.side(got, 0)["Left after the move"], "5,500")
        to = self.side(got, 1)
        self.assertEqual((to["Birds there, all flocks"], to["After the move"], to["Capacity"], to["Room left"]),
                         ("0", "500", "8,000", "7,500"))
        self.assertEqual(self.bad(got), [])

    def test_before_the_receiving_shed_is_chosen_only_the_sending_side_shows(self):
        self.assertEqual(len(self.strip(to_shed="")["groups"]), 1)

    def test_too_many_birds_is_said_exactly_when_posting_refuses(self):
        for quantity, ok in ((6000, True), (6001, False)):
            with self.subTest(quantity=quantity):
                self.assertEqual(not self.bad(self.strip(quantity=str(quantity))), ok)
                row = self.make(quantity)
                self.assertEqual(posts(row, self.admin), ok)
                if ok:
                    workflow.remove(LayerBirdTransfer.objects.get(pk=row.pk), self.admin, "test")

    def test_too_little_room_is_said_exactly_when_posting_refuses(self):
        self.w["shed_b"].capacity = 500
        self.w["shed_b"].save()
        for quantity, ok in ((501, False), (500, True)):
            with self.subTest(quantity=quantity):
                self.assertEqual(not self.bad(self.strip(quantity=str(quantity))), ok)
                self.assertEqual(posts(self.make(quantity), self.admin), ok)

    def test_correcting_a_posted_move_does_not_count_it_against_itself(self):
        made = self.make(5000)
        self.assertTrue(posts(made, self.admin))
        got = self.strip(pk=made.pk, quantity="6000")
        self.assertEqual(self.bad(got), [])
        self.assertEqual((self.side(got, 0)["Left after the move"], self.side(got, 1)["After the move"]),
                         ("0", "6,000"))

    def test_mixing_is_explained_only_when_another_flock_is_chosen(self):
        self.assertFalse([n for n in self.strip()["notes"] if "mixing" in n["text"]])
        other = LayerFlock.objects.create(name="OTHER-1", farm=self.w["farm"], breed=self.w["breed"])
        got = self.strip(to_flock=other.pk, reason="Make up numbers")
        (note,) = [n for n in got["notes"] if "mixing" in n["text"]]
        self.assertIn("costs so far move with the birds", note["text"])
        self.assertIn("into OTHER-1", got["groups"][1]["title"])
        html = self.client.get(reverse("layer_bird_transfer_add")).content.decode()
        self.assertIn("Another flock mixes them and needs a reason.", html)
        self.assertNotIn("any medication hold go with them; its breed", html)


class HealthTests(Base):
    def strip(self, pk=None, **fields):
        body = {"kind": "medicine", "item": self.w["medicine"].pk, "quantity": "1", "birds_treated": "100",
                "route": "water", "withdrawal_days": "0", **fields}
        return self.ask(pk=pk, key="health_event", **body).get("context")

    def event(self, days, day=DAY, birds=100, quantity="1", posted=True):
        row = LayerHealthEvent.objects.create(date=day, flock=self.w["flock"], shed=self.w["shed_a"],
                                              kind="medicine", item=self.w["medicine"], quantity=Decimal(quantity),
                                              birds_treated=birds, withdrawal_days=days)
        return post(row, self.admin) if posted else row

    def test_the_form_is_in_four_parts_in_order(self):
        html = self.client.get(reverse("layer_health_event_add")).content.decode()
        marks = [html.index(f">{heading}</div>") for heading in
                 ("What was given", "How much", "Why, and by whom", "Egg withdrawal")]
        self.assertEqual(marks, sorted(marks))
        self.assertLess(marks[0], html.index('id="id_kind"'))
        self.assertLess(marks[3], html.index('id="id_withdrawal_days"'))
        other = self.client.get(reverse("layer_daily_record_add")).content.decode()
        self.assertNotIn('class="col-12 layer-section"', other)

    def test_until_when_the_eggs_are_held_as_the_saved_entry_will_say(self):
        shown = self.items(self.strip(withdrawal_days="7"))
        made = self.event(7, posted=False)
        self.assertEqual(shown["Eggs held by this entry"], f"until {made.withdrawal_until:%d-%b-%Y}")
        self.assertEqual(self.items(self.strip())["Eggs held by this entry"], "not held (no withdrawal days)")

    def test_an_earlier_longer_hold_still_stands_and_is_not_counted_against_itself(self):
        earlier = self.event(20, day=DAY - timedelta(days=2))
        got = self.strip(withdrawal_days="3")
        until = f"{earlier.withdrawal_until:%d-%b-%Y}"
        self.assertEqual(self.items(got)["Already held by earlier medicine"], f"until {until}")
        self.assertIn(f"must not be sold until {until}", " ".join(n["text"] for n in got["notes"]))
        self.assertNotIn("Already held by earlier medicine", self.items(self.strip(pk=earlier.pk,
                                                                                  withdrawal_days="3")))

    def test_more_birds_than_the_shed_holds_is_said_exactly_when_posting_refuses(self):
        for birds, ok in ((6000, True), (6001, False)):
            with self.subTest(birds=birds):
                got = self.strip(birds_treated=str(birds))
                self.assertEqual(not [n for n in got["notes"] if n["problem"]], ok)
                self.assertEqual(posts(self.event(0, birds=birds, quantity="0.001", posted=False), self.admin), ok)

    def test_the_store_figure_is_given_in_the_items_stock_unit(self):
        item = self.w["medicine"]
        item.storage_uom = item.consumption_uom = None
        item.save()
        self.assertNotIn("Vial", self.items(self.strip())["In store"])
        item.storage_uom = UnitOfMeasurement.objects.create(name="Vial for test", symbol="Vial")
        item.save()
        self.assertIn(" Vial at ", self.items(self.strip())["In store"])

    def test_the_store_figure_warns_over_what_can_be_issued(self):
        held = self.items(self.strip())["In store"].split(" at ")[0].split(" ")[0]
        self.assertFalse([n for n in self.strip(quantity=held.replace(",", ""))["notes"] if n["problem"]])
        over = Decimal(held.replace(",", "")) + Decimal("0.001")
        got = self.strip(quantity=str(over))
        self.assertIn("cannot be posted", " ".join(n["text"] for n in got["notes"] if n["problem"]))
        self.assertFalse(posts(self.event(0, quantity=str(over), posted=False), self.admin))


class StageLineTests(Base):
    def line(self, flock=None):
        reply = self.client.get(reverse("layer_flock_detail", args=[(flock or self.w["flock"]).pk]))
        self.assertEqual(reply.status_code, 200)
        return reply

    def now(self, reply):
        return [name for name, state in reply.context["stage_line"]["steps"] if state == "now"]

    def test_a_housed_flock_is_at_the_stage_its_age_gives(self):
        flock = self.w["flock"]
        for weeks, stage in ((1, "Brooding"), (10, "Growing"), (40, "Laying")):
            flock.hatch_date = timezone.localdate() - timedelta(weeks=weeks)
            flock.save()
            with self.subTest(weeks=weeks):
                reply = self.line()
                self.assertEqual(self.now(reply), [stage])
                self.assertContains(reply, f'aria-current="step">{stage}</li>')

    def test_a_planned_flock_is_told_what_comes_first_then_next(self):
        new = make_world()
        flock = new["flock"]
        reply = self.line(flock)
        self.assertEqual((self.now(reply), reply.context["stage_line"]["next"]["text"]),
                         (["Planned"], "Next: record the chick receipt"))
        self.assertEqual(reply.context["stage_line"]["next"]["url"], reverse("layer_chick_receipt_add"))
        post(make_receipt(new), self.admin)
        self.assertEqual(self.line(flock).context["stage_line"]["next"]["text"], "Next: place the birds")

    def test_a_vaccination_that_is_overdue_is_the_next_thing_said(self):
        LayerVaccinationSchedule.objects.create(name="Lasota", age_days=2)
        todo = self.line().context["stage_line"]["next"]
        self.assertIn("Next vaccination: Lasota", todo["text"])
        self.assertTrue(todo["problem"])

    def test_a_closed_flock_says_when_and_why(self):
        post(LayerBirdSale.objects.create(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"],
                                          customer=make_customer(), birds=6000, rate=Decimal("90")), self.admin)
        post(LayerFlockClosure.objects.create(date=timezone.localdate(), flock=self.w["flock"]), self.admin)
        reply = self.line()
        self.assertEqual(self.now(reply), ["Closed"])
        self.assertIn("Closed on", reply.context["stage_line"]["next"]["text"])
        self.assertEqual([state for _n, state in reply.context["stage_line"]["steps"]][:4], ["done"] * 4)

    def test_without_the_right_to_add_there_is_no_link(self):
        new = make_world()
        self.user_with("layer_flock_list", name="looker")
        self.assertEqual(self.line(new["flock"]).context["stage_line"]["next"]["url"], "")
