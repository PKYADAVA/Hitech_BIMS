"""The totals above the master lists, and the mark on equipment that needs repair."""
from django.test import TestCase
from django.urls import reverse

from layer.models import LayerEquipment, LayerFlock
from layer.tests.factories import housed_world


class MasterTotalsBase(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def cards(self, name, **query):
        reply = self.client.get(reverse(name), query)
        self.assertEqual(reply.status_code, 200)
        return {label: value for label, value, *_ in reply.context["cards"]}, reply


class GenericMasterTests(MasterTotalsBase):
    def test_records_active_and_inactive(self):
        shown, reply = self.cards("layer_breed_list")
        self.assertEqual((shown["Records"], shown["Active"], shown["Inactive"]), ("1", "1", "0"))
        self.assertContains(reply, "Within the filters")
        self.w["breed"].is_active = False
        self.w["breed"].save()
        shown, _ = self.cards("layer_breed_list")
        self.assertEqual((shown["Records"], shown["Active"], shown["Inactive"]), ("1", "0", "1"))

    def test_the_totals_follow_the_filters(self):
        shown, _ = self.cards("layer_breed_list", status="inactive")
        self.assertEqual((shown["Records"], shown["Active"], shown["Inactive"]), ("0", "0", "0"))
        shown, _ = self.cards("layer_breed_list", q="no such breed")
        self.assertEqual(shown["Records"], "0")


class EquipmentTests(MasterTotalsBase):
    def make(self, name, status):
        return LayerEquipment.objects.create(name=name, farm=self.w["farm"], status=status)

    def test_needs_repair_is_counted_and_stands_out(self):
        self.make("Fan 1", LayerEquipment.WORKING)
        self.make("Fan 2", LayerEquipment.REPAIR)
        reply = self.client.get(reverse("layer_equipment_list"))
        cards = {label: (value, *rest) for label, value, *rest in reply.context["cards"]}
        self.assertEqual(cards["Records"], ("2",))
        self.assertEqual(cards["Needs repair"], ("1", True))
        self.assertContains(reply, '<span class="badge text-bg-danger">Needs repair</span>', html=True)
        self.assertNotContains(reply, '<span class="badge text-bg-danger">Working</span>', html=True)

    def test_nothing_to_repair_is_not_marked(self):
        self.make("Fan 1", LayerEquipment.WORKING)
        reply = self.client.get(reverse("layer_equipment_list"))
        (card,) = [c for c in reply.context["cards"] if c[0] == "Needs repair"]
        self.assertEqual(list(card), ["Needs repair", "0", False])
        self.assertNotContains(reply, "text-bg-danger")


class FlockListTests(MasterTotalsBase):
    def test_flocks_by_status_and_live_birds(self):
        LayerFlock.objects.create(name="PLAN-1", farm=self.w["farm"], breed=self.w["breed"])
        shown, reply = self.cards("layer_flock_list")
        self.assertEqual((shown["Flocks"], shown["Planned"], shown["Active"], shown["Closed"], shown["Live birds"]),
                         ("2", "1", "1", "0", "6,000"))
        self.assertContains(reply, "Within the filters")
        self.assertContains(reply, '<td class="text-end">6,000</td>', html=True)         # grouped like the tile

    def test_the_totals_follow_the_filters(self):
        shown, _ = self.cards("layer_flock_list", status="planned")
        self.assertEqual((shown["Flocks"], shown["Live birds"]), ("0", "0"))
        shown, _ = self.cards("layer_flock_list", q=self.w["flock"].name)
        self.assertEqual((shown["Flocks"], shown["Live birds"]), ("1", "6,000"))
