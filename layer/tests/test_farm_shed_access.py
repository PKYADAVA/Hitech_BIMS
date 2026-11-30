"""Farm and shed limits: a group may be held to some Layer farms or sheds, and nothing outside them is
listed, opened, offered in a dropdown, counted or reported - on the web, on the phone or in alerts.

The fixture puts one record of every kind in three places: the user's own farm and shed, a second house on
the same farm ("Quartz"), and another farm of the same unit ("Zulu"). The sweeps then open every Layer
screen and phone address as a limited user and look for the other places' names and record numbers.
"""
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.test import TestCase
from django.urls import NoReverseMatch, reverse

from layer import api as layer_api
from layer import forms as layer_forms
from layer import views
from layer.models import (LayerBirdLedger, LayerBirdSale, LayerBirdTransfer, LayerBranchAccess, LayerChickReceipt,
                          LayerCustomerReceipt, LayerDailyRecord, LayerEggCollection, LayerEggDispatch, LayerEggGrading,
                          LayerEggInspection, LayerEggPacking, LayerEggSale, LayerEggSaleReturn, LayerEggTransfer,
                          LayerEquipment, LayerExpenseCategory, LayerFarm, LayerFarmAccess, LayerFeedConsumption,
                          LayerFlock, LayerFlockBudget, LayerFlockClosure, LayerFlockExpense, LayerHealthEvent,
                          LayerPlacement, LayerSalesOrder, LayerShed, LayerShedAccess, LayerShedSensor,
                          LayerStockVerification, LayerWeightRecord)
from layer.registry import MODULE, MULTI
from layer.scoping import (RULES, access_for, allowed_branch_ids, allowed_farm_ids, allowed_shed_ids, scope)
from layer.tests.factories import make_branch, plain_user, post, sales_world

DAY = date(2026, 3, 12)
BASE = "/api/v1/layer"
SETTINGS_TAB = "layer_workflow_settings"        # administrators' page: it lists every unit, farm and shed


class PlacesBase(TestCase):
    """The user's farm (``farm``/``mine``), a second house on it (``quartz``) and another farm (``zulu``)."""

    @classmethod
    def setUpTestData(cls):
        from environmental_monitoring.models import Hub, Sensor

        w = cls.w = sales_world()
        cls.admin = w["admin"]
        cls.unit, cls.farm, cls.breed = w["branch"], w["farm"], w["breed"]
        cls.mine, cls.quartz = w["shed_a"], w["shed_b"]
        LayerShed.objects.filter(pk=cls.quartz.pk).update(name="Quartz House")
        cls.quartz.refresh_from_db()
        cls.flock = w["flock"]
        cls.quartz_flock = cls._flock("QUARTZ-FLOCK", cls.farm, cls.quartz)

        cls.zulu = LayerFarm.objects.create(name="Zulu Farm", branch=cls.unit, egg_store=w["egg_store"],
                                            feed_store=w["store"])
        cls.zulu_shed = LayerShed.objects.create(farm=cls.zulu, name="Zulu House", capacity=9000)
        cls.zulu_flock = cls._flock("ZULU-FLOCK", cls.zulu, cls.zulu_shed)
        cls.zulu_annex = LayerShed.objects.create(farm=cls.zulu, name="Zulu Annex", capacity=9000)

        cls.category = LayerExpenseCategory.objects.create(name="Litter")
        cls.hub = Hub.objects.create(name="Hub", ip_address="10.0.0.9", device_id="hub-access")
        cls.here = cls._records("mine", cls.farm, cls.mine, cls.flock, Sensor)
        cls.there = cls._records("quartz", cls.farm, cls.quartz, cls.quartz_flock, Sensor, farm_level=False)
        cls.away = cls._records("zulu", cls.zulu, cls.zulu_shed, cls.zulu_flock, Sensor)

    @classmethod
    def _flock(cls, name, farm, shed):
        flock = LayerFlock.objects.create(name=name, farm=farm, breed=cls.breed, status=LayerFlock.ACTIVE,
                                          hatch_date=date(2025, 10, 1))
        cls._birds(flock, shed, 1000)
        return flock

    @classmethod
    def _birds(cls, flock, shed, quantity, kind="opening"):
        LayerBirdLedger.objects.create(
            date=date(2026, 3, 1), flock=flock, shed=shed, movement_type=kind, quantity=quantity,
            source_content_type=ContentType.objects.get_for_model(LayerFlock), source_object_id=flock.pk)

    @classmethod
    def _records(cls, tag, farm, shed, flock, Sensor, farm_level=True):
        """One record of every kind about this shed and flock; with ``farm_level``, about the farm too.
        Drafts: who may see them does not depend on posting."""
        w = cls.w
        grade = w["grades"]["M"]
        common = {"date": DAY, "flock": flock, "shed": shed}
        out = {
            "chick_receipt": LayerChickReceipt.objects.create(date=DAY, flock=flock, supplier=w["supplier"],
                                                              qty_received=100, rate=Decimal("40")),
            "flock_closure": LayerFlockClosure.objects.create(date=DAY, flock=flock),
            "flock_expense": LayerFlockExpense.objects.create(date=DAY, flock=flock, category=cls.category,
                                                              amount=Decimal("10")),
            "placement": LayerPlacement.objects.create(kind="opening", quantity=10, **common),
            "daily_record": LayerDailyRecord.objects.create(mortality=1, **common),
            "feed_consumption": LayerFeedConsumption.objects.create(item=w["feed"], quantity_kg=Decimal("5"),
                                                                    **common),
            "weight_record": LayerWeightRecord.objects.create(sample_size=10, avg_weight_g=Decimal("1500"), **common),
            "health_event": LayerHealthEvent.objects.create(item=w["vaccine"], quantity=Decimal("1"),
                                                            birds_treated=10, **common),
            "egg_collection": LayerEggCollection.objects.create(round=w["morning"], good=30, **common),
            "egg_inspection": LayerEggInspection.objects.create(sample_size=10, **common),
            "bird_sale": LayerBirdSale.objects.create(customer=w["customer"], birds=5, rate=Decimal("100"), **common),
            # within one farm: a move between farms is seen from either end (see test_cross_farm)
            "bird_transfer": LayerBirdTransfer.objects.create(
                date=DAY, flock=flock, from_shed=shed, quantity=5,
                to_shed=cls.zulu_annex if farm == cls.zulu else (cls.quartz if shed != cls.quartz else cls.mine)),
        }
        extras = {"budget": LayerFlockBudget.objects.create(flock=flock),
                  "equipment": LayerEquipment.objects.create(name=f"{tag} fan", farm=farm, shed=shed),
                  "sensor": LayerShedSensor.objects.create(shed=shed,
                                                           sensor=Sensor.objects.create(hub=cls.hub, device_id=f"{tag}-sensor"))}
        if farm_level:
            sale = LayerEggSale.objects.create(date=DAY, farm=farm, customer=w["customer"])
            out.update({
                "egg_grading": LayerEggGrading.objects.create(date=DAY, farm=farm, ungraded_used=10),
                "egg_packing": LayerEggPacking.objects.create(date=DAY, farm=farm, grade=grade,
                                                              pack_unit=w["tray"], packs=1),
                "egg_sale": sale,
                "egg_sale_return": LayerEggSaleReturn.objects.create(date=DAY, sale=sale),
                "customer_receipt": LayerCustomerReceipt.objects.create(
                    date=DAY, farm=farm, customer=w["customer"], amount=Decimal("10"), account=w["account"]),
                "sales_order": LayerSalesOrder.objects.create(date=DAY, farm=farm, customer=w["customer"]),
                "egg_dispatch": LayerEggDispatch.objects.create(date=DAY, farm=farm, customer=w["customer"]),
                "stock_verification": LayerStockVerification.objects.create(date=DAY, farm=farm),
                "egg_transfer": LayerEggTransfer.objects.create(
                    date=DAY, from_farm=farm, to_farm=cls.farm if farm != cls.farm else cls.zulu, ungraded_qty=1),
            })
        out["_extras"] = extras
        return out

    def docs(self, records):
        return {k: v for k, v in records.items() if k != "_extras"}

    def number(self, key, record):
        return str(getattr(record, views.DOCS[key]["number"]))

    def limited(self, name="hand", units=None, farms=None, sheds=None, group=None):
        """A user in one group with the given lists (``None`` = no list of that kind)."""
        group = group or Group.objects.create(name=f"{name} group")
        for model, field, values in ((LayerBranchAccess, "branches", units), (LayerFarmAccess, "farms", farms),
                                     (LayerShedAccess, "sheds", sheds)):
            if values is not None:
                model.objects.create(group=group).__getattribute__(field).set(values)
        return plain_user(name, [group])


# ==========================================================================
# the rules
# ==========================================================================
class RuleTests(PlacesBase):
    def test_every_document_type_is_in_the_rules(self):
        for key, cfg in views.DOCS.items():
            self.assertIn(cfg["model"]._meta.model_name, RULES, key)

    def test_a_model_left_out_of_the_rules_fails_instead_of_showing_everything(self):
        with self.assertRaises(KeyError):
            scope(self.admin, Group.objects.all())

    def test_a_user_with_no_lists_is_not_limited(self):
        user = self.limited()
        self.assertIsNone(access_for(user))
        self.assertIsNone(allowed_farm_ids(user))
        self.assertEqual(scope(user, LayerShed.objects.all()).count(), LayerShed.objects.count())

    def test_administrators_are_never_limited(self):
        group = Group.objects.create(name="held")
        LayerShedAccess.objects.create(group=group)
        self.admin.groups.add(group)
        self.assertIsNone(access_for(self.admin))

    def test_a_farm_list_gives_those_farms_their_sheds_and_their_unit(self):
        user = self.limited(farms=[self.farm])
        self.assertEqual(allowed_farm_ids(user), {self.farm.pk})
        self.assertEqual(allowed_branch_ids(user), {self.unit.pk})
        self.assertEqual(allowed_shed_ids(user), {self.mine.pk, self.quartz.pk})    # for shed-by-shed figures
        self.assertEqual(set(scope(user, LayerShed.objects.all())), {self.mine, self.quartz})

    def test_a_shed_list_narrows_the_farms_too(self):
        user = self.limited(sheds=[self.mine])
        self.assertEqual(allowed_farm_ids(user), {self.farm.pk})
        self.assertEqual(allowed_shed_ids(user), {self.mine.pk})
        self.assertEqual(list(scope(user, LayerShed.objects.all())), [self.mine])

    def test_within_a_group_each_list_narrows_the_one_above(self):
        elsewhere = make_branch("Elsewhere")
        user = self.limited(units=[elsewhere], farms=[self.farm])
        self.assertEqual(allowed_farm_ids(user), set())
        self.assertEqual(list(scope(user, LayerDailyRecord.objects.all())), [])
        other = self.limited("two", farms=[self.farm], sheds=[self.zulu_shed])
        self.assertEqual((allowed_farm_ids(other), allowed_shed_ids(other)), (set(), set()))

    def test_an_empty_list_permits_nothing(self):
        for name, lists in (("a", {"farms": []}), ("b", {"sheds": []})):
            user = self.limited(name, **lists)
            self.assertEqual(allowed_farm_ids(user), set(), lists)
            self.assertEqual(list(scope(user, LayerShed.objects.all())), [], lists)

    def test_several_groups_add_up_and_a_group_with_no_list_does_not_lift_the_limit(self):
        user = self.limited(sheds=[self.mine])
        second = Group.objects.create(name="zulu group")
        LayerFarmAccess.objects.create(group=second).farms.add(self.zulu)
        user.groups.add(second, Group.objects.create(name="no lists"))
        self.assertEqual(allowed_farm_ids(user), {self.farm.pk, self.zulu.pk})
        # the shed list holds the first farm to one house; the farm list gives all of the second's
        self.assertEqual(set(scope(user, LayerShed.objects.all())), {self.mine, self.zulu_shed, self.zulu_annex})

    def test_a_unit_list_still_covers_farms_added_later(self):
        user = self.limited(units=[self.unit])
        new = LayerFarm.objects.create(name="Newer Farm", branch=self.unit)
        self.assertIn(new.pk, allowed_farm_ids(user))

    def test_a_flock_is_seen_through_the_sheds_it_has_been_in_or_before_it_is_housed(self):
        planned = LayerFlock.objects.create(name="PLANNED", farm=self.farm, breed=self.breed)
        user = self.limited(sheds=[self.mine])
        seen = set(scope(user, LayerFlock.objects.all()))
        self.assertEqual(seen, {self.flock, planned})
        # birds that have moved on leave their history behind
        self._birds(self.quartz_flock, self.mine, 5, "transfer")
        self._birds(self.quartz_flock, self.mine, -5, "transfer")
        self.assertIn(self.quartz_flock, set(scope(user, LayerFlock.objects.all())))

    def test_a_bird_transfer_needs_both_of_its_sheds(self):
        user = self.limited(sheds=[self.mine])
        self.assertEqual(list(scope(user, LayerBirdTransfer.objects.all())), [])
        both = self.limited("both", sheds=[self.mine, self.quartz])
        self.assertIn(self.here["bird_transfer"], scope(both, LayerBirdTransfer.objects.all()))

    def test_every_kind_of_record_follows_the_farm_and_shed_lists(self):
        farm_user, shed_user = self.limited("f", farms=[self.farm]), self.limited("s", sheds=[self.mine])
        for key, cfg in views.DOCS.items():
            with self.subTest(key=key):
                held = set(views.doc_queryset(cfg, farm_user))
                self.assertIn(self.here[key], held)
                self.assertNotIn(self.away[key], held)
                if key in self.there:
                    self.assertIn(self.there[key], held)
                    self.assertNotIn(self.there[key], set(views.doc_queryset(cfg, shed_user)))
                self.assertNotIn(self.away[key], set(views.doc_queryset(cfg, shed_user)))
        for kind, model in (("equipment", LayerEquipment), ("sensor", LayerShedSensor), ("budget", LayerFlockBudget)):
            got = set(scope(shed_user, model.objects.all()))
            self.assertEqual(got, {self.here["_extras"][kind]}, kind)

    def test_equipment_not_in_any_shed_follows_the_farm(self):
        loose = LayerEquipment.objects.create(name="Generator", farm=self.farm)
        self.assertIn(loose, scope(self.limited(sheds=[self.mine]), LayerEquipment.objects.all()))


# ==========================================================================
# every screen and phone address
# ==========================================================================
class SweepMixin:
    """``HIDDEN``: names that must appear nowhere. ``hidden_records()``: the records that must not be opened."""

    HIDDEN = ()

    def setUp(self):
        cache.clear()
        self.user = self.make_user()
        self.client.force_login(self.user)

    def hidden_numbers(self):
        return [self.number(key, rec) for records in self.hidden_records() for key, rec in self.docs(records).items()]

    def assert_clean(self, url, text, numbers=True):
        for name in self.HIDDEN:
            self.assertNotIn(name, text, f"{name!r} shows on {url}")
        if numbers:
            for number in self.hidden_numbers():
                self.assertNotRegex(text, rf"{number}(?!\d)", f"{number} shows on {url}")

    def screen_urls(self):
        urls = []
        for section in MODULE["sections"]:
            for tab, _label in section["tabs"]:
                if tab == SETTINGS_TAB:
                    continue
                urls.append(reverse(tab))
                try:
                    urls.append(reverse(tab.replace("_list", "_add")) if tab.endswith("_list") else reverse(tab))
                except NoReverseMatch:
                    pass
        urls += [reverse(f"layer_{key}_multi") for key in MULTI]
        return list(dict.fromkeys(urls))

    def test_no_screen_list_form_or_dropdown_shows_another_place(self):
        for url in self.screen_urls():
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertIn(response.status_code, (200, 302), url)
                if response.status_code == 200:
                    self.assert_clean(url, response.content.decode(errors="ignore"))

    def test_no_report_shows_another_place_even_when_asked_for_it(self):
        reports = [tab for s in MODULE["sections"] if s["label"] == "Reports" for tab, _ in s["tabs"]]
        self.assertGreater(len(reports), 15)
        asks = ["", f"?farm={self.zulu.pk}", f"?flock={self.zulu_flock.pk}",
                f"?flock={self.quartz_flock.pk}&from=2026-03-01&to=2026-03-31", "?from=2026-03-01&to=2026-03-31"]
        for tab in reports:
            for ask in asks:
                url = reverse(tab) + ask
                with self.subTest(url=url):
                    response = self.client.get(url + ("&" if ask else "?") + "export=json")
                    self.assertEqual(response.status_code, 200, url)
                    body = response.json()
                    self.assert_clean(url, json.dumps([body["title"], body["headers"], body["rows"]]))
                    page = self.client.get(url)
                    self.assert_clean(url, page.content.decode(errors="ignore"))

    def test_records_of_another_place_cannot_be_opened_changed_or_removed(self):
        for records in self.hidden_records():
            for key, rec in self.docs(records).items():
                with self.subTest(key=key, record=str(rec)):
                    for name in ("detail", "edit"):
                        url = reverse(f"layer_{key}_{name}", args=[rec.pk])
                        self.assertEqual(self.client.get(url).status_code, 404, url)
                    for name in ("action", "delete"):
                        url = reverse(f"layer_{key}_{name}", args=[rec.pk])
                        self.assertEqual(self.client.post(url, {"action": "submit"}).status_code, 404, url)
                    url = reverse(f"layer_{key}_attachments", args=[rec.pk])
                    self.assertEqual(self.client.get(url).status_code, 404, url)
                    for url in (f"{BASE}/docs/{key}/{rec.pk}/", f"{BASE}/docs/{key}/{rec.pk}/attachments"):
                        self.assertEqual(self.client.get(url).status_code, 404, url)
                    self.assertTrue(type(rec).objects.filter(pk=rec.pk, status="draft").exists())

    def test_what_is_the_users_own_still_opens(self):
        for key, rec in self.docs(self.here).items():
            if key in self.NOT_OWN:
                continue
            with self.subTest(key=key):
                url = reverse(f"layer_{key}_detail", args=[rec.pk])
                self.assertEqual(self.client.get(url).status_code, 200, url)
                self.assertEqual(self.client.get(f"{BASE}/docs/{key}/{rec.pk}/").status_code, 200, key)

    def test_no_phone_list_choice_or_report_shows_another_place(self):
        manifest = self.client.get(f"{BASE}/manifest").json()["data"]
        self.assert_clean("manifest", json.dumps(manifest))
        urls = [f"{BASE}/docs/{key}/" for key in views.DOCS]
        urls += [f"{BASE}/masters/{key}/" for key in layer_api._master_configs()]
        urls += [f"{BASE}/lookups/farms/", f"{BASE}/lookups/flocks/"]
        for section in manifest["sections"]:
            for item in section["items"]:
                if item["kind"] in ("doc", "master"):
                    kind = "docs" if item["kind"] == "doc" else "masters"
                    urls += [f"{BASE}/{kind}/{item['key']}/options/{f['name']}" for f in item.get("fields", [])
                             if f.get("options_url")]
                elif item["kind"] == "report":
                    for ask in ("", f"?farm={self.zulu.pk}", f"?flock={self.zulu_flock.pk}"):
                        urls.append(f"{BASE}/reports/{item['key']}/{ask}")
        self.assertTrue(any("/options/" in u for u in urls))
        for url in urls:
            with self.subTest(url=url):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200, url)
                body = response.json()["data"]
                if isinstance(body, dict):
                    body = {k: v for k, v in body.items() if k in ("results", "title", "headers", "rows")}
                self.assert_clean(url, json.dumps(body))

    def test_hidden_farms_and_sheds_cannot_be_opened(self):
        for farm_or_shed, pk in self.hidden_places():
            with self.subTest(place=farm_or_shed, pk=pk):
                for name in ("detail", "edit"):
                    url = reverse(f"layer_{farm_or_shed}_{name}", args=[pk])
                    self.assertEqual(self.client.get(url).status_code, 404, url)
                for name in ("toggle_active", "delete"):
                    url = reverse(f"layer_{farm_or_shed}_{name}", args=[pk])
                    self.assertEqual(self.client.post(url).status_code, 404, url)
                self.assertEqual(self.client.get(f"{BASE}/masters/{farm_or_shed}/{pk}/").status_code, 404)

    def test_the_page_helpers_answer_only_for_the_users_places(self):
        for name, ask in (("layer_shed_options", f"?flock={self.zulu_flock.pk}"),
                          ("layer_receipt_options", f"?flock={self.zulu_flock.pk}"),
                          ("layer_shed_climate", f"?shed={self.zulu_shed.pk}")):
            self.assertEqual(self.client.get(reverse(name) + ask).status_code, 404, name)
        sheds = self.client.get(reverse("layer_shed_options") + f"?flock={self.flock.pk}").json()["sheds"]
        self.assertEqual({s["id"] for s in sheds}, self.my_shed_ids())

    def test_a_posted_form_cannot_name_another_place(self):
        before = LayerDailyRecord.objects.count()
        for flock, shed in self.hidden_pairs():
            body = {"date": "2026-03-13", "flock": flock.pk, "shed": shed.pk, "mortality": 1, "culls": 0}
            self.assertEqual(self.client.post(reverse("layer_daily_record_add"), body).status_code, 200)
            response = self.client.post(f"{BASE}/docs/daily_record/", json.dumps(body), content_type="application/json")
            self.assertEqual(response.status_code, 400)
        self.assertEqual(LayerDailyRecord.objects.count(), before)


class FarmLimitSweepTests(SweepMixin, PlacesBase):
    HIDDEN = ("Zulu", "ZULU")
    NOT_OWN = ()

    def make_user(self):
        return self.limited(farms=[self.farm])

    def hidden_records(self):
        return [self.away]

    def hidden_places(self):
        return [("farm", self.zulu.pk), ("shed", self.zulu_shed.pk)]

    def hidden_pairs(self):
        return [(self.zulu_flock, self.zulu_shed), (self.flock, self.zulu_shed)]

    def my_shed_ids(self):
        return {self.mine.pk, self.quartz.pk}

    def assert_clean(self, url, text, numbers=True):
        # the receiving farm of the user's own egg transfer is theirs to name: eggs may be sent to any farm
        if "egg_transfer" in url or "egg-transfer" in url:
            text = text.replace("Zulu Farm", "")
        super().assert_clean(url, text, numbers)


class ShedLimitSweepTests(SweepMixin, PlacesBase):
    HIDDEN = ("Zulu", "ZULU", "Quartz", "QUARTZ")
    NOT_OWN = ("bird_transfer",)                       # its other end is a house outside the list

    def make_user(self):
        return self.limited(sheds=[self.mine])

    def hidden_records(self):
        moved = {"bird_transfer": self.here["bird_transfer"], "_extras": {}}
        return [self.away, self.there, moved]

    def hidden_places(self):
        return [("farm", self.zulu.pk), ("shed", self.zulu_shed.pk), ("shed", self.quartz.pk)]

    def hidden_pairs(self):
        return [(self.zulu_flock, self.zulu_shed), (self.flock, self.quartz), (self.quartz_flock, self.mine)]

    def my_shed_ids(self):
        return {self.mine.pk}

    def assert_clean(self, url, text, numbers=True):
        if "egg_transfer" in url or "egg-transfer" in url:
            text = text.replace("Zulu Farm", "")
        super().assert_clean(url, text, numbers)


# ==========================================================================
# figures
# ==========================================================================
class FigureTests(PlacesBase):
    def test_farm_figures_cover_only_the_users_sheds(self):
        from layer.views_farm import farm_queryset
        whole = farm_queryset(self.admin).get(pk=self.farm.pk)
        mine = farm_queryset(self.limited(sheds=[self.mine])).get(pk=self.farm.pk)
        self.assertEqual((whole.shed_count, mine.shed_count), (2, 1))
        self.assertEqual(whole.live_birds - mine.live_birds, 1000)
        self.assertEqual(mine.total_capacity, self.mine.capacity)
        self.assertEqual((whole.active_flocks, mine.active_flocks), (2, 1))

    def test_the_dashboard_and_phone_headline_count_only_the_users_birds(self):
        user = self.limited(sheds=[self.mine])
        self.client.force_login(user)
        held = sum(LayerBirdLedger.objects.filter(shed=self.mine).values_list("quantity", flat=True))
        response = self.client.get(reverse("layer_dashboard"))
        self.assertEqual(response.context["live_birds"], held)
        figures = {f["label"]: f["value"] for f in self.client.get(f"{BASE}/summary").json()["data"]}
        self.assertEqual(figures["Live Birds"], held)

    def test_pending_counts_and_egg_stock_stay_inside_the_limit(self):
        LayerPlacement.objects.filter(pk__in=[self.here["placement"].pk, self.away["placement"].pk]).update(
            status="submitted")
        self.client.force_login(self.limited(farms=[self.farm]))
        context = self.client.get(reverse("layer_dashboard")).context
        self.assertEqual(context["pending"]["Placements awaiting action"], 1)
        self.client.force_login(self.limited("nothing", farms=[]))
        context = self.client.get(reverse("layer_dashboard")).context
        self.assertEqual(context["laying_cards"]["Graded eggs in stock"], 0)
        self.assertEqual(context["pending"]["Placements awaiting action"], 0)

    def test_hen_day_over_some_sheds_uses_only_their_eggs_and_birds(self):
        from layer.services import eggs
        LayerEggCollection.objects.filter(pk=self.here["egg_collection"].pk).update(status="posted")
        whole = eggs.hen_day_pct(self.flock, DAY)
        self.assertEqual(eggs.hen_day_pct(self.flock, DAY, shed_ids={self.mine.pk}), whole)
        self.assertIsNone(eggs.hen_day_pct(self.flock, DAY, shed_ids={self.quartz.pk}))

    def test_alerts_about_a_flock_reach_only_those_who_may_open_it(self):
        from alerthub.detectors.layer import _may_see
        users = {"farm": self.limited("f", farms=[self.farm]), "shed": self.limited("s", sheds=[self.mine]),
                 "zulu": self.limited("z", farms=[self.zulu])}
        told = {name for name, user in users.items() if _may_see(self.flock.pk)(user)}
        self.assertEqual(told, {"farm", "shed"})
        self.assertEqual({n for n, u in users.items() if _may_see(self.quartz_flock.pk)(u)}, {"farm"})


# ==========================================================================
# adding and moving farms and sheds
# ==========================================================================
class NewPlaceTests(PlacesBase):
    def farm_body(self, name="Fresh Farm", **over):
        return {"name": name, "branch": self.unit.pk, "is_active": "on", **over}

    def shed_body(self, name="Fresh House", farm=None):
        return {"farm": (farm or self.farm).pk, "name": name, "shed_type": "layer", "housing": "cage",
                "capacity": 100, "is_active": "on"}

    def test_a_person_held_to_farms_cannot_add_a_farm_and_is_told_why(self):
        user = self.limited(farms=[self.farm])
        form = layer_forms.LayerFarmForm(self.farm_body(), user=user)
        self.assertFalse(form.is_valid())
        self.assertIn("limited to listed farms", " ".join(form.non_field_errors()))
        self.client.force_login(user)
        response = self.client.get(reverse("layer_farm_list"))
        self.assertNotContains(response, 'data-bs-target="#farmDrawer"')
        self.assertNotContains(response, reverse("layer_farm_add"))

    def test_a_person_held_to_a_unit_still_adds_farms_there(self):
        user = self.limited(units=[self.unit])
        self.assertTrue(layer_forms.LayerFarmForm(self.farm_body(), user=user).is_valid())
        self.client.force_login(user)
        self.assertContains(self.client.get(reverse("layer_farm_list")), reverse("layer_farm_add"))

    def test_a_person_held_to_farms_adds_sheds_on_those_farms_only(self):
        user = self.limited(farms=[self.farm])
        self.assertTrue(layer_forms.LayerShedForm(self.shed_body(), user=user).is_valid())
        self.assertFalse(layer_forms.LayerShedForm(self.shed_body(farm=self.zulu), user=user).is_valid())

    def test_a_person_held_to_sheds_cannot_add_one(self):
        user = self.limited(sheds=[self.mine])
        form = layer_forms.LayerShedForm(self.shed_body(), user=user)
        self.assertFalse(form.is_valid())
        self.assertIn("limited to listed sheds", " ".join(form.non_field_errors()))
        self.client.force_login(user)
        response = self.client.get(reverse("layer_shed_list"))
        self.assertNotContains(response, reverse("layer_shed_multi"))

    def test_a_limited_person_can_still_edit_their_farm_and_shed_without_moving_them(self):
        user = self.limited(sheds=[self.mine])
        farm = LayerFarm.objects.get(pk=self.farm.pk)
        form = layer_forms.LayerFarmForm(self.farm_body(name=farm.name), instance=farm, user=user)
        self.assertEqual(list(form.fields["branch"].queryset), [self.unit])
        self.assertTrue(form.is_valid(), form.errors)
        shed = LayerShed.objects.get(pk=self.mine.pk)
        form = layer_forms.LayerShedForm(self.shed_body(name=shed.name), instance=shed, user=user)
        self.assertEqual(list(form.fields["farm"].queryset), [self.farm])
