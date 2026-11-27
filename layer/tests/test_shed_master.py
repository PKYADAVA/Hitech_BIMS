"""The Shed Master: register, detail, form and fittings - and the bird figures behind them.

Birds housed, live birds and the flocks in a shed are never stored: they are worked out from the bird ledger,
so these tests hold the figures to that ledger through placements, losses, transfers and reversals.
"""
import io
from datetime import date

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Sum
from django.test import TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from layer import workflow
from layer.forms import LayerShedForm
from layer.models import (LayerBirdLedger, LayerBirdTransfer, LayerBranchAccess, LayerDailyRecord, LayerEquipment,
                          LayerFarm, LayerFlock, LayerPlacement, LayerShed, LayerShedSensor, WorkflowDocument)
from layer.services import flock as flock_svc
from layer.tests.factories import (housed_world, make_branch, make_placement, make_receipt, make_world,
                                   plain_user, post)
from user.models import GroupTabPermission


def shed_body(farm, **over):
    body = {"farm": farm.pk, "name": "Layer House 9", "shed_type": "layer", "housing": "cage",
            "length_ft": "300", "width_ft": "45", "capacity": "20000", "feeder_type": "chain", "feeder_count": "8",
            "drinker_type": "nipple", "drinker_count": "4000", "egg_collection_system": "belt", "remarks": "",
            "is_active": "on"}
    body.update(over)
    return body


class ShedBase(TestCase):
    def setUp(self):
        self.w = housed_world()                                   # 6,000 birds in Shed A; capacity 8,000 each
        self.admin, self.farm = self.w["admin"], self.w["farm"]
        self.a, self.b = self.w["shed_a"], self.w["shed_b"]
        self.client.force_login(self.admin)

    def held(self, shed):
        s = flock_svc.shed_stats([shed.pk])[shed.pk]
        return s["housed"], s["live"]

    def move(self, qty, frm=None, to=None, on=date(2026, 3, 10)):
        return post(LayerBirdTransfer.objects.create(date=on, flock=self.w["flock"], from_shed=frm or self.a,
                                                     to_shed=to or self.b, quantity=qty), self.admin)

    def cancel(self, doc):
        workflow.transition(type(doc).objects.get(pk=doc.pk), "cancel", self.admin, reason="Entered wrongly")

    def second_flock(self, qty, shed, on=date(2026, 3, 4)):
        flock = LayerFlock.objects.create(name="F-second", farm=self.farm, breed=self.w["breed"])
        w2 = dict(self.w, flock=flock)
        receipt = post(make_receipt(w2, qty=qty, free=0, dead=0, on=date(2026, 3, 3)), self.admin)
        placement = post(make_placement(w2, receipt, shed, qty, on=on), self.admin)
        return flock, placement

    def user_with(self, name, tab="layer_shed_list", **rights):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code=tab, **rights)
        return plain_user(name, [group]), group


# ==========================================================================
# the figures
# ==========================================================================
class ShedFigureTests(ShedBase):
    def test_no_bird_balance_is_stored_on_a_shed(self):
        stored = [f.name for f in LayerShed._meta.fields]
        for name in ("birds_housed", "housed", "live_birds", "current_birds", "birds", "flock", "occupied"):
            self.assertNotIn(name, stored)

    def test_a_placement_is_both_housed_and_live(self):
        self.assertEqual(self.held(self.a), (6000, 6000))
        self.assertEqual(self.held(self.b), (0, 0))

    def test_losses_reduce_live_birds_but_not_birds_housed(self):
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 10), flock=self.w["flock"], shed=self.a,
                                             mortality=25, culls=5), self.admin)
        self.assertEqual(self.held(self.a), (6000, 5970))

    def test_a_transfer_carries_birds_housed_with_the_birds(self):
        self.move(1000)
        self.assertEqual(self.held(self.a), (5000, 5000))
        self.assertEqual(self.held(self.b), (1000, 1000))

    def test_the_sheds_add_up_to_the_flock_and_the_gap_is_its_losses(self):
        """A moved bird must not be counted as housed twice."""
        self.move(1000)
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 12), flock=self.w["flock"], shed=self.b,
                                             mortality=7, culls=3), self.admin)
        a, b = self.held(self.a), self.held(self.b)
        self.assertEqual(a[0] + b[0], self.w["flock"].birds_housed())
        self.assertEqual(b, (1000, 990))

    def test_reversing_one_of_two_transfers_takes_its_birds_out_of_housed_too(self):
        self.move(1000)
        second = self.move(500, on=date(2026, 3, 11))
        self.cancel(second)
        self.assertEqual(self.held(self.b), (1000, 1000))
        self.assertEqual(self.held(self.a), (5000, 5000))

    def test_a_flock_that_has_left_does_not_pile_up_in_housed(self):
        self.move(6000)
        self.assertEqual(self.held(self.a), (0, 0))
        self.assertEqual(flock_svc.shed_stats([self.a.pk])[self.a.pk]["flocks"], [])
        self.assertEqual(self.held(self.b), (6000, 6000))

    def test_a_cancelled_placement_leaves_nothing_behind(self):
        _, placement = self.second_flock(2000, self.b)
        self.assertEqual(self.held(self.b), (2000, 2000))
        self.cancel(placement)
        self.assertEqual(self.held(self.b), (0, 0))

    def test_two_flocks_in_one_shed_are_both_shown_and_added_up(self):
        second, _ = self.second_flock(1000, self.a)
        stats = flock_svc.shed_stats([self.a.pk])[self.a.pk]
        self.assertEqual((stats["housed"], stats["live"]), (7000, 7000))
        self.assertEqual({(f["flock"].pk, f["live"]) for f in stats["flocks"]},
                         {(self.w["flock"].pk, 6000), (second.pk, 1000)})

    def test_live_birds_are_exactly_the_ledger(self):
        self.move(1234)
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 12), flock=self.w["flock"], shed=self.b,
                                             mortality=7, culls=0), self.admin)
        for shed in (self.a, self.b):
            ledger = LayerBirdLedger.objects.filter(shed=shed).aggregate(t=Sum("quantity"))["t"] or 0
            self.assertEqual(self.held(shed)[1], ledger)
            self.assertEqual(self.held(shed)[1], flock_svc.shed_birds(shed.pk))


# ==========================================================================
# capacity
# ==========================================================================
class ShedCapacityTests(ShedBase):
    def test_a_transfer_cannot_take_a_shed_over_capacity(self):
        LayerShed.objects.filter(pk=self.b.pk).update(capacity=500)
        t = LayerBirdTransfer.objects.create(date=date(2026, 3, 10), flock=self.w["flock"], from_shed=self.a,
                                             to_shed=self.b, quantity=501)
        with self.assertRaises(ValidationError):
            post(t, self.admin)
        self.assertEqual(self.held(self.b), (0, 0))

    def test_capacity_cannot_be_set_below_the_birds_held(self):
        form = LayerShedForm(shed_body(self.farm, name=self.a.name, capacity="5999"), instance=self.a, user=self.admin)
        self.assertFalse(form.is_valid())
        self.assertIn("6,000", str(form.errors["capacity"]))

    def test_a_reversal_is_never_blocked_and_the_overfull_shed_is_flagged(self):
        """Undoing a posted entry must stay possible; the register says when the result is over capacity."""
        out = self.move(1000)                                      # A 5,000 of 8,000
        _, _ = self.second_flock(3000, self.a, on=date(2026, 3, 11))   # A 8,000: full
        self.cancel(out)                                           # the 1,000 come back
        self.assertEqual(self.held(self.a)[1], 9000)
        resp = self.client.get(reverse("layer_shed_list"))
        row = next(r for r in resp.context["rows"] if r["shed"].pk == self.a.pk)
        self.assertTrue(row["over"])
        self.assertEqual(resp.context["kpis"]["over"], 1)
        self.assertContains(resp, "Over capacity")
        self.assertContains(self.client.get(reverse("layer_shed_detail", args=[self.a.pk])), "Over capacity")


# ==========================================================================
# the register
# ==========================================================================
class ShedRegisterTests(ShedBase):
    def names(self, query=""):
        resp = self.client.get(reverse("layer_shed_list") + query)
        self.assertEqual(resp.status_code, 200)
        return sorted(r["shed"].name for r in resp.context["rows"])

    def setUp(self):
        super().setUp()
        self.other_unit = make_branch()
        self.other_farm = LayerFarm.objects.create(name="Leafy Farm", branch=self.other_unit)
        self.far = LayerShed.objects.create(farm=self.other_farm, name="Far House", shed_type="layer",
                                            housing="floor", capacity=0, is_active=False)

    def test_it_shows_the_columns_asked_for(self):
        html = self.client.get(reverse("layer_shed_list")).content.decode()
        for heading in ("Code", "Shed", "Farm", "Unit", "Capacity", "Birds housed", "Live birds", "Active flock",
                        "Status"):
            self.assertIn(f">{heading}</th>", html)
        self.assertIn(self.w["flock"].name, html)
        self.assertIn(self.w["branch"].name, html)

    def test_each_filter_narrows_the_list(self):
        self.assertEqual(self.names(), ["Far House", "Shed A", "Shed B"])
        self.assertEqual(self.names(f"?unit={self.other_unit.pk}"), ["Far House"])
        self.assertEqual(self.names(f"?farm={self.farm.pk}"), ["Shed A", "Shed B"])
        self.assertEqual(self.names("?shed_type=layer"), ["Far House"])
        self.assertEqual(self.names("?housing=floor"), ["Far House"])
        self.assertEqual(self.names("?status=inactive"), ["Far House"])
        self.assertEqual(self.names("?status=active"), ["Shed A", "Shed B"])
        self.assertEqual(self.names("?occupancy=occupied"), ["Shed A"])
        self.assertEqual(self.names("?occupancy=empty"), ["Far House", "Shed B"])
        self.assertEqual(self.names("?q=far+house"), ["Far House"])
        self.assertEqual(self.names("?q=leafy"), ["Far House"])

    def test_nonsense_in_the_address_is_ignored(self):
        self.assertEqual(len(self.names("?unit=abc&farm=-1x&shed_type=zzz&occupancy=maybe&page=99")), 3)

    def test_a_shed_emptied_by_transfer_moves_between_the_occupancy_filters(self):
        self.move(6000)
        self.assertEqual(self.names("?occupancy=occupied"), ["Shed B"])

    def test_the_cards_cover_every_shed_whatever_the_filter(self):
        k = self.client.get(reverse("layer_shed_list") + "?q=far").context["kpis"]
        self.assertEqual((k["sheds"], k["active"], k["occupied"], k["empty"], k["capacity"], k["birds"], k["over"]),
                         (3, 2, 1, 1, 16000, 6000, 0))
        self.assertEqual(k["utilisation"], round(6000 * 100 / 16000))

    def test_birds_in_a_shed_with_no_limit_do_not_inflate_the_share_used(self):
        LayerShed.objects.filter(pk=self.b.pk).update(capacity=0)
        self.move(2000)
        k = self.client.get(reverse("layer_shed_list")).context["kpis"]
        self.assertEqual((k["birds"], k["capacity"]), (6000, 8000))
        self.assertEqual(k["utilisation"], 50)                     # 4,000 of 8,000

    def test_every_shed_is_sent_together_without_a_query_for_every_shed(self):
        def queries():
            with CaptureQueriesContext(connection) as seen:
                self.assertEqual(self.client.get(reverse("layer_shed_list")).status_code, 200)
            return len(seen)

        self.client.get(reverse("layer_shed_list"))                # warm the session and menu caches
        few = queries()
        for i in range(30):
            LayerShed.objects.create(farm=self.farm, name=f"Bulk {i:02d}")
        self.assertLessEqual(queries(), few + 2)
        resp = self.client.get(reverse("layer_shed_list"))
        self.assertEqual(len(resp.context["rows"]), 33)
        self.assertEqual(resp.context["more"], 0)
        self.assertContains(resp, "layer-register")
        # an old ?page= link still opens the whole register
        self.assertEqual(len(self.client.get(reverse("layer_shed_list") + "?page=2").context["rows"]), 33)

    def test_the_page_has_breadcrumbs_cards_the_add_table_and_the_quick_add_drawer(self):
        html = self.client.get(reverse("layer_shed_list")).content.decode()
        for needle in ("ds-breadcrumb", "lm-kpi", 'id="shedDrawer"', f'href="{reverse("layer_shed_multi")}"',
                       'name="occupancy"', reverse("layer_shed_detail", args=[self.a.pk])):
            self.assertIn(needle, html)

    def test_a_user_limited_to_one_unit_sees_only_its_sheds(self):
        user, group = self.user_with("scoped", can_view=True, can_edit=True)
        LayerBranchAccess.objects.create(group=group).branches.add(self.other_unit)
        self.client.force_login(user)
        resp = self.client.get(reverse("layer_shed_list"))
        self.assertEqual([r["shed"].name for r in resp.context["rows"]], ["Far House"])
        self.assertEqual((resp.context["kpis"]["sheds"], resp.context["kpis"]["birds"]), (1, 0))
        for name in ("layer_shed_detail", "layer_shed_edit"):
            self.assertEqual(self.client.get(reverse(name, args=[self.a.pk])).status_code, 404, name)

    def test_a_view_only_user_gets_no_add_edit_or_delete(self):
        user, _ = self.user_with("viewer", can_view=True)
        self.client.force_login(user)
        for url in (reverse("layer_shed_list"), reverse("layer_shed_detail", args=[self.b.pk])):
            html = self.client.get(url).content.decode()
            for hidden in ("Quick add", 'title="Edit"', "> Edit<", 'title="Delete"', "> Delete<", "Deactivate",
                           reverse("layer_shed_multi")):
                self.assertNotIn(hidden, html, f"{url}: {hidden}")
        self.assertEqual(self.client.post(reverse("layer_shed_add"), shed_body(self.farm)).status_code, 403)
        self.assertEqual(self.client.post(reverse("layer_shed_edit", args=[self.b.pk]),
                                          shed_body(self.farm)).status_code, 403)
        self.assertEqual(self.client.post(reverse("layer_shed_delete", args=[self.b.pk])).status_code, 403)
        self.assertEqual(LayerShed.objects.filter(farm=self.farm).count(), 2)

    def test_a_user_without_the_tab_cannot_open_a_shed(self):
        user, _ = self.user_with("farmonly", tab="layer_farm_list", can_view=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("layer_shed_detail", args=[self.a.pk])).status_code, 302)
        self.assertEqual(self.client.get(reverse("layer_shed_list")).status_code, 302)


# ==========================================================================
# the detail page
# ==========================================================================
class ShedDetailTests(ShedBase):
    def test_it_adds_up_to_the_register_and_lists_what_is_in_the_shed(self):
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 10), flock=self.w["flock"], shed=self.a,
                                             mortality=25, culls=0), self.admin)
        resp = self.client.get(reverse("layer_shed_detail", args=[self.a.pk]))
        row = resp.context["row"]
        self.assertEqual((row["housed"], row["live"], resp.context["free"]), (6000, 5975, 2025))
        self.assertEqual(sum(f["live"] for f in row["flocks"]), 5975)
        self.assertIsNotNone(row["flocks"][0]["age_weeks"])
        self.assertEqual([m.movement_type for m in resp.context["movements"]], ["mortality", "placement"])
        self.assertContains(resp, LayerPlacement.objects.get().placement_no)

    def test_a_reversal_shows_as_one(self):
        self.cancel(self.move(100))
        self.assertContains(self.client.get(reverse("layer_shed_detail", args=[self.b.pk])), "Reversal")

    def test_equipment_and_sensors_come_from_their_own_masters(self):
        from environmental_monitoring.models import Hub, Sensor
        LayerEquipment.objects.create(name="Chain feeder line 1", equipment_type="feeder", farm=self.farm, shed=self.a)
        LayerEquipment.objects.create(name="Farm generator", equipment_type="generator", farm=self.farm)
        hub = Hub.objects.create(name="H", ip_address="10.0.0.1", device_id="hub-1")
        sensor = Sensor.objects.create(hub=hub, device_id="s-1", alias="House temp", temperature_c=27, humidity_pct=60)
        LayerShedSensor.objects.create(shed=self.a, sensor=sensor)
        resp = self.client.get(reverse("layer_shed_detail", args=[self.a.pk]))
        self.assertContains(resp, "Chain feeder line 1")
        self.assertNotContains(resp, "Farm generator")
        self.assertContains(resp, "House temp")

    def test_an_empty_shed_opens(self):
        resp = self.client.get(reverse("layer_shed_detail", args=[self.b.pk]))
        self.assertContains(resp, "The shed is empty.")
        self.assertContains(resp, "No equipment is recorded")

    def test_a_shed_with_no_limit_shows_no_percentage(self):
        LayerShed.objects.filter(pk=self.a.pk).update(capacity=0)
        resp = self.client.get(reverse("layer_shed_detail", args=[self.a.pk]))
        self.assertEqual((resp.context["row"]["used"], resp.context["free"]), (None, None))

    def test_the_farm_page_links_to_each_shed(self):
        self.assertContains(self.client.get(reverse("layer_farm_detail", args=[self.farm.pk])),
                            reverse("layer_shed_detail", args=[self.a.pk]))


# ==========================================================================
# the form
# ==========================================================================
class ShedFormTests(ShedBase):
    def test_the_fittings_are_saved_and_the_area_is_worked_out(self):
        resp = self.client.post(reverse("layer_shed_add"), shed_body(self.farm, remarks="East row"))
        shed = LayerShed.objects.get(name="Layer House 9")
        self.assertRedirects(resp, reverse("layer_shed_detail", args=[shed.pk]))
        self.assertEqual((shed.feeder_type, shed.feeder_count, shed.drinker_type, shed.drinker_count,
                          shed.egg_collection_system), ("chain", 8, "nipple", 4000, "belt"))
        self.assertEqual(shed.area_sqft, 13500)
        self.assertEqual(shed.created_by, self.admin)

    def test_the_quick_add_drawer_needs_only_the_essentials(self):
        self.client.post(reverse("layer_shed_add"), {"farm": self.farm.pk, "name": "Quick House", "shed_type": "layer",
                                                     "housing": "cage", "capacity": "100", "is_active": "on"})
        shed = LayerShed.objects.get(name="Quick House")
        self.assertEqual((shed.feeder_type, shed.feeder_count, shed.egg_collection_system), ("", None, ""))

    def test_a_negative_number_of_feeders_is_refused(self):
        resp = self.client.post(reverse("layer_shed_add"), shed_body(self.farm, feeder_count="-1"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("feeder_count", resp.context["form"].errors)

    def moved(self, shed, farm):
        return LayerShedForm(shed_body(farm, name=shed.name, capacity="8000"),
                             instance=LayerShed.objects.get(pk=shed.pk), user=self.admin)

    def test_a_shed_with_bird_history_cannot_be_moved_to_another_farm(self):
        other = make_world()["farm"]
        form = self.moved(self.a, other)
        self.assertFalse(form.is_valid())
        self.assertIn("cannot be moved", str(form.errors["farm"]))
        self.move(6000)                                            # empty now, but its history stays on this farm
        self.assertFalse(self.moved(self.a, other).is_valid())

    def test_a_shed_with_equipment_cannot_be_moved(self):
        LayerEquipment.objects.create(name="Fan", equipment_type="fan", farm=self.farm, shed=self.b)
        self.assertFalse(self.moved(self.b, make_world()["farm"]).is_valid())

    def test_an_unused_shed_can_still_be_moved(self):
        form = self.moved(self.b, LayerFarm.objects.create(name="New Site", branch=self.w["branch"]))
        self.assertTrue(form.is_valid(), form.errors)

    def test_a_refused_edit_still_names_the_shed_and_its_real_farm(self):
        other = make_world()["farm"]
        resp = self.client.post(reverse("layer_shed_edit", args=[self.a.pk]),
                                shed_body(other, name="Renamed", capacity="8000"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual((resp.context["obj"].name, resp.context["obj"].farm_id), ("Shed A", self.farm.pk))
        self.assertEqual(LayerShed.objects.get(pk=self.a.pk).farm_id, self.farm.pk)

    def test_a_shed_with_birds_cannot_be_deleted(self):
        resp = self.client.post(reverse("layer_shed_delete", args=[self.a.pk]), follow=True)
        self.assertTrue(LayerShed.objects.filter(pk=self.a.pk).exists())
        self.assertContains(resp, "cannot be deleted")

    def test_nothing_on_the_shed_pages_writes_to_the_bird_ledger(self):
        before = list(LayerBirdLedger.objects.values_list("pk", "quantity"))
        self.client.post(reverse("layer_shed_add"), shed_body(self.farm))
        self.client.post(reverse("layer_shed_edit", args=[self.a.pk]),
                         shed_body(self.farm, name=self.a.name, capacity="9000"))
        self.client.post(reverse("layer_shed_toggle_active", args=[self.a.pk]))
        for url in (reverse("layer_shed_list"), reverse("layer_shed_detail", args=[self.a.pk]),
                    reverse("layer_shed_edit", args=[self.a.pk])):
            self.assertEqual(self.client.get(url).status_code, 200, url)
        self.assertEqual(list(LayerBirdLedger.objects.values_list("pk", "quantity")), before)


# ==========================================================================
# the multiple-entry table, the phone and the demo data
# ==========================================================================
class ShedElsewhereTests(ShedBase):
    def test_the_table_keeps_to_the_essentials_and_still_saves(self):
        resp = self.client.get(reverse("layer_shed_multi"))
        labels = [h["label"] for h in resp.context["headings"]]
        for left_out in ("Feeder type", "Feeders", "Drinker type", "Drinkers", "Egg collection", "Remarks"):
            self.assertNotIn(left_out, labels)
        self.assertEqual(len(labels), 7, labels)
        resp = self.client.post(reverse("layer_shed_multi"), {
            "farm": self.farm.pk, "row": ["0"], "r0-name": "Table House", "r0-shed_type": "layer",
            "r0-housing": "cage", "r0-capacity": "100", "r0-is_active": "on"})
        self.assertRedirects(resp, reverse("layer_shed_list"))
        self.assertEqual(LayerShed.objects.get(name="Table House").feeder_type, "")

    def test_the_phone_gets_the_fittings_from_the_server_without_an_app_change(self):
        manifest = self.client.get("/api/v1/layer/manifest").json()["data"]
        item = next(i for s in manifest["sections"] for i in s["items"] if i["key"] == "shed")
        fields = {f["name"]: f for f in item["fields"]}
        for name in ("feeder_type", "feeder_count", "drinker_type", "drinker_count", "egg_collection_system", "remarks"):
            self.assertIn(name, fields)
        self.assertEqual(item["columns"], ["Code", "Shed", "Farm", "Unit", "Type", "Capacity", "Birds housed",
                                           "Live birds", "Flock(s)"])

    def test_the_phone_list_matches_the_web_figures(self):
        rows = self.client.get("/api/v1/layer/masters/shed/").json()["data"]
        cells = next(r for r in rows if r["id"] == self.a.pk)["cells"]
        self.assertEqual([str(c) for c in cells[6:]], ["6000", "6000", self.w["flock"].name])

    def test_an_older_phone_sending_only_the_old_fields_still_works(self):
        resp = self.client.post("/api/v1/layer/masters/shed/",
                                {"farm": self.farm.pk, "name": "Old Phone Shed", "shed_type": "layer",
                                 "housing": "cage", "capacity": 10}, content_type="application/json")
        self.assertEqual(resp.status_code, 201, resp.content)

    def test_the_demo_fittings_fill_only_sheds_with_none_and_never_overwrite(self):
        from layer.management.commands.seed_layer_demo import Command
        farm = LayerFarm.objects.create(name="Sunrise Layer Farm", branch=self.w["branch"])
        blank = LayerShed.objects.create(farm=farm, name="Layer House 1", shed_type="layer")
        typed = LayerShed.objects.create(farm=farm, name="Layer House 2", shed_type="layer", drinker_type="cup")
        elsewhere = self.a
        cmd = Command()
        cmd.stdout = io.StringIO()
        cmd._shed_details(self.admin)
        blank.refresh_from_db(), typed.refresh_from_db(), elsewhere.refresh_from_db()
        self.assertEqual((blank.feeder_type, blank.drinker_type, blank.egg_collection_system),
                         ("chain", "nipple", "belt"))
        self.assertEqual((typed.drinker_type, typed.feeder_type), ("cup", ""))
        self.assertEqual(elsewhere.feeder_type, "")                # only the demo farms
        stamp = LayerShed.objects.get(pk=blank.pk).updated_at
        cmd._shed_details(self.admin)
        self.assertEqual(LayerShed.objects.get(pk=blank.pk).updated_at, stamp)


# ==========================================================================
# the migration
# ==========================================================================
class ShedMasterMigrationTests(TransactionTestCase):
    """0019 only adds blank fields: sheds that exist keep everything, and it reverses cleanly."""

    before = [("layer", "0018_standard_rights")]
    after = [("layer", "0019_shed_master")]

    def _migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_sheds_survive_unchanged(self):
        old = self._migrate(self.before)
        unit = old.get_model("layer", "LayerBranch").objects.create(name="Old Unit", code="LBR-9101")
        farm = old.get_model("layer", "LayerFarm").objects.create(name="Old Farm", code="LF-9101", branch=unit)
        shed = old.get_model("layer", "LayerShed").objects.create(farm=farm, name="Old Shed", code="LS-9101",
                                                                  capacity=1234)
        new = self._migrate(self.after)
        row = new.get_model("layer", "LayerShed").objects.get(pk=shed.pk)
        self.assertEqual((row.name, row.capacity, row.farm_id), ("Old Shed", 1234, farm.pk))
        self.assertEqual((row.feeder_type, row.feeder_count, row.drinker_type, row.drinker_count,
                          row.egg_collection_system, row.remarks), ("", None, "", None, "", ""))

    def test_it_reverses_cleanly_and_the_models_agree(self):
        old = self._migrate(self.before)
        self.assertNotIn("feeder_type", [f.name for f in old.get_model("layer", "LayerShed")._meta.fields])
        self._migrate(self.after)
        call_command("makemigrations", "layer", "--check", "--dry-run", verbosity=0)
