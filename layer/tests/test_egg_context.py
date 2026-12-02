"""The figures on the Egg Collection, Egg Inspection and Egg Packing forms. Where a preview says an entry cannot
be posted, posting must refuse it, and only then."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.urls import reverse

from layer import workflow
from layer.models import LayerEggCollection, LayerEggInspection, LayerEggPacking, LayerStockSettings
from layer.tests.factories import make_egg_world, post
from layer.tests.test_day_context import DAY, Base
from layer.tests.test_eggs import collect, grade


def posts(row, user):
    try:
        workflow.transition(workflow.transition(row, "submit", user), "post", user)
    except ValidationError:
        return False
    return True


class EggBase(Base):
    def setUp(self):
        super().setUp()
        make_egg_world(self.w)

    def bad(self, got):
        return [n["text"] for n in got["notes"] if n["problem"]]


class CollectionTests(EggBase):
    def strip(self, pk=None, **fields):
        counts = {"good": "3000", "dirty": "100", "floor": "50", "double_yolk": "10", "cracked": "20",
                  "broken": "10", "soft_shell": "5", "abnormal": "0", "rejected": "5", **fields}
        return self.ask(pk=pk, key="egg_collection", round=self.w["morning"].pk, **counts).get("context")

    def test_totals_by_what_becomes_of_the_eggs(self):
        got = self.strip()
        shown = self.items(got)
        self.assertEqual(got["title"], f"{self.w['flock'].name} in Shed A, {self.w['farm'].name}")
        self.assertEqual((shown["Birds that could lay"], shown["For grading"], shown["Wasted"],
                          shown["Eggs this round"], shown["Wasted share"], shown["Eggs per 100 birds, the day"]),
                         ("6,000", "3,160", "40", "3,200", "1.25%", "53.3"))
        self.assertEqual(self.bad(got), [])

    def test_more_eggs_than_birds_is_said_exactly_when_posting_refuses(self):
        for total, ok in ((6001, False), (6000, True)):
            with self.subTest(total=total):
                got = self.strip(good=str(total), dirty="0", floor="0", double_yolk="0", cracked="0", broken="0",
                                 soft_shell="0", rejected="0")
                self.assertEqual(not self.bad(got), ok)
                row = collect(self.w, day=DAY, good=total)
                self.assertEqual(posts(row, self.admin), ok)
                if not ok:
                    row.delete()                      # a refused entry stays submitted and would hold the round

    def test_other_rounds_the_same_day_count_toward_the_birds(self):
        post(collect(self.w, day=DAY, rnd="evening", good=3000), self.admin)
        for more, ok in ((3000, True), (3001, False)):
            with self.subTest(more=more):
                got = self.strip(good=str(more), dirty="0", floor="0", double_yolk="0", cracked="0", broken="0",
                                 soft_shell="0", rejected="0")
                self.assertEqual(self.items(got)["Other rounds today"], "3,000")
                self.assertEqual(not self.bad(got), ok)

    def test_correcting_a_posted_collection_does_not_count_it_against_itself(self):
        made = post(collect(self.w, day=DAY, good=6000), self.admin)
        got = self.strip(pk=made.pk, good="6000", dirty="0", floor="0", double_yolk="0", cracked="0", broken="0",
                         soft_shell="0", rejected="0")
        self.assertEqual(self.bad(got), [])
        self.assertNotIn("Other rounds today", self.items(got))

    def test_no_egg_store_is_said_exactly_when_posting_refuses(self):
        farm = self.w["farm"]
        farm.egg_store = None
        farm.save()
        got = self.strip()
        self.assertIn("has no egg store set", " ".join(self.bad(got)))
        row = collect(self.w, day=DAY, good=100)
        self.assertFalse(posts(row, self.admin))
        row.delete()
        got = self.strip(good="0", dirty="0", floor="0", double_yolk="0")          # nothing to stock, nothing to refuse
        self.assertEqual(self.bad(got), [])

    def test_no_ungraded_egg_item_is_said_before_the_store(self):
        cfg = LayerStockSettings.get_solo()
        cfg.ungraded_egg_item = None
        cfg.save()
        self.assertIn("No ungraded egg item is set", " ".join(self.bad(self.strip())))
        self.assertFalse(posts(collect(self.w, day=DAY, good=100), self.admin))

    def test_the_same_round_already_entered_is_pointed_to(self):
        earlier = collect(self.w, day=DAY, good=100)
        got = self.strip()
        (note,) = [n for n in got["notes"] if n["problem"]]
        self.assertIn(f"{earlier} already covers this flock, shed, day and round", note["text"])
        self.assertEqual(note["url"], reverse("layer_egg_collection_detail", args=[earlier.pk]))
        self.assertEqual(self.bad(self.strip(pk=earlier.pk)), [])                  # not against itself

    def test_the_form_is_in_two_parts_under_the_totals(self):
        html = self.client.get(reverse("layer_egg_collection_add")).content.decode()
        box = html.index('id="layer-context-box"')
        first, second = html.index(">For grading (stocked as ungraded eggs)</div>"), html.index(">Wasted (written off)</div>")
        self.assertLess(box, first)
        self.assertLess(first, html.index('id="id_good"'))
        self.assertLess(html.index('id="id_double_yolk"'), second)
        self.assertLess(second, html.index('id="id_cracked"'))


class InspectionTests(EggBase):
    def strip(self, pk=None, sample="200", cracked="3", dirty="2", blood_spots="1", weak_shell="0"):
        return self.ask(pk=pk, key="egg_inspection", sample_size=sample, cracked=cracked, dirty=dirty,
                        blood_spots=blood_spots, weak_shell=weak_shell).get("context")

    def test_defect_rate_limit_and_result(self):
        shown = self.items(self.strip())
        self.assertEqual((shown["Eggs inspected"], shown["Defective eggs"], shown["Defect rate"], shown["Limit"],
                          shown["Result"]), ("200", "6", "3.00%", "5.00%", "passes"))

    def test_the_result_is_what_the_saved_inspection_will_say(self):
        for defects in (10, 11):                                     # 5.00% of 200 passes, 5.50% does not
            with self.subTest(defects=defects):
                shown = self.items(self.strip(cracked=str(defects), dirty="0", blood_spots="0"))
                saved = LayerEggInspection.objects.create(
                    date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], sample_size=200, cracked=defects)
                self.assertEqual(shown["Result"] == "passes", saved.passed)
                self.assertEqual(shown["Defect rate"], f"{saved.defect_pct.normalize():.2f}%")

    def test_a_count_over_the_sample_is_refused_and_said(self):
        got = self.strip(sample="10", cracked="11", dirty="0", blood_spots="0")
        self.assertIn("Cracked cannot be more than the eggs inspected.", self.bad(got))
        row = LayerEggInspection(date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], sample_size=10, cracked=11)
        with self.assertRaises(ValidationError):
            row.clean()

    def test_the_rate_shows_above_the_defect_counts(self):
        html = self.client.get(reverse("layer_egg_inspection_add")).content.decode()
        self.assertLess(html.index('id="id_sample_size"'), html.index('id="layer-context-box"'))
        self.assertLess(html.index('id="layer-context-box"'), html.index('id="id_cracked"'))


class PackingTests(EggBase):
    def setUp(self):
        super().setUp()
        post(collect(self.w, day=DAY, good=3000), self.admin)
        post(grade(self.w, 3000, {"M": 3000}, day=DAY), self.admin)            # 3,000 eggs of grade M in store

    def strip(self, pk=None, packs="5", **fields):
        body = {"farm": self.w["farm"].pk, "grade": self.w["grades"]["M"].pk, "pack_unit": self.w["crate"].pk,
                "packs": packs, **fields}
        return self.ask(pk=pk, key="egg_packing", **body).get("context")

    def make(self, packs, **fields):
        return LayerEggPacking.objects.create(date=DAY, farm=self.w["farm"], grade=self.w["grades"]["M"],
                                              pack_unit=self.w["crate"], packs=packs, **fields)

    def test_the_eggs_in_the_packs_and_what_is_left_loose(self):
        got = self.strip()
        shown = self.items(got)
        code = self.w["grades"]["M"].code
        self.assertEqual(got["title"], f"Grade {code} eggs at {self.w['farm'].name}")
        self.assertEqual((shown["Eggs in these packs"], shown[f"Grade {code} in stock"], shown["Already packed"],
                          shown["Loose, to pack"], shown["Loose after this packing"]),
                         ("5 x 360 = 1,800", "3,000", "0", "3,000", "1,200"))
        self.assertEqual(self.bad(got), [])

    def test_more_than_is_held_loose_is_said_exactly_when_posting_refuses(self):
        for packs, ok in ((9, False), (8, True)):                        # 3,240 and 2,880 eggs, against 3,000
            with self.subTest(packs=packs):
                self.assertEqual(not self.bad(self.strip(packs=str(packs))), ok)
                row = self.make(packs)
                self.assertEqual(posts(row, self.admin), ok)
                if not ok:
                    row.delete()

    def test_eggs_already_packed_are_not_loose(self):
        post(self.make(5), self.admin)
        shown = self.items(self.strip(packs="3"))
        self.assertEqual((shown["Already packed"], shown["Loose, to pack"], shown["Loose after this packing"]),
                         ("1,800", "1,200", "120"))
        self.assertTrue(self.bad(self.strip(packs="4")))

    def test_correcting_a_posted_packing_does_not_count_it_against_itself(self):
        made = post(self.make(8), self.admin)
        got = self.strip(pk=made.pk, packs="8")
        self.assertEqual(self.bad(got), [])
        self.assertEqual(self.items(got)["Already packed"], "0")

    def test_packing_material_in_store_is_said_exactly_when_posting_refuses(self):
        for quantity, ok in ((501, False), (500, True)):
            with self.subTest(quantity=quantity):
                got = self.strip(material_item=self.w["pad"].pk, material_qty=str(quantity))
                self.assertEqual(not self.bad(got), ok)
                row = self.make(1, material_item=self.w["pad"], material_qty=Decimal(quantity))
                self.assertEqual(posts(row, self.admin), ok)
                if not ok:
                    row.delete()

    def test_no_egg_store_is_said_exactly_when_posting_refuses(self):
        row = self.make(1)
        farm = self.w["farm"]
        farm.egg_store = None
        farm.save()
        self.assertIn("has no egg store set", " ".join(self.bad(self.strip())))
        self.assertFalse(posts(row, self.admin))
