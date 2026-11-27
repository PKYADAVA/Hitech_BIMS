"""What an inactive farm may still be used for: nothing new goes to it; what is there can be looked after, sold and
moved out; money can be received; and old entries can be corrected.

The fixture is the cross-farm one: 6,000 birds in Shed A of the first farm from 2 March, with 3,100 eggs graded on
the 10th, and a second farm with its own stores and one shed."""
from datetime import date
from unittest import mock

from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.urls import reverse

from layer import forms as layer_forms
from layer import workflow
from layer.models import (LayerBirdSale, LayerBirdTransfer, LayerChickReceipt, LayerCustomerReceipt,
                          LayerDailyRecord, LayerEggCollection, LayerEggGrading, LayerEggInspection,
                          LayerEggPacking, LayerEggSale, LayerEggSaleReturn, LayerEggTransfer, LayerFarm,
                          LayerFeedConsumption, LayerFlock, LayerFlockClosure, LayerFlockExpense,
                          LayerHealthEvent, LayerPlacement, LayerSalesOrder, LayerShed,
                          LayerStockVerification, LayerWeightRecord)
from layer.services import farm_status, overview
from layer.tests.factories import make_receipt
from layer.tests.test_cross_farm import AFTER, BASE, BEFORE, MOVE, CrossBase

SHED_ENTRIES = (LayerDailyRecord, LayerFeedConsumption, LayerWeightRecord, LayerHealthEvent, LayerEggCollection,
                LayerBirdSale)
EGG_WORK = (LayerEggGrading, LayerEggPacking, LayerEggSale, LayerSalesOrder, LayerStockVerification)
ALWAYS = (LayerCustomerReceipt, LayerEggSaleReturn, LayerFlockExpense, LayerFlockClosure)


class Base(CrossBase):
    def off(self, farm):
        LayerFarm.objects.filter(pk=farm.pk).update(is_active=False)
        farm.refresh_from_db()

    def refused(self, doc):
        """The fields the inactive-farm rules refuse."""
        try:
            farm_status.check(doc)
        except ValidationError as e:
            return set(e.message_dict)
        return set()

    def offered(self, form_class, field, instance=None):
        form = form_class(user=self.admin, **({"instance": instance} if instance else {}))
        return set(form.fields[field].queryset.values_list("pk", flat=True))

    def new_flock(self, farm, name="NEW-ON-IT"):
        return LayerFlock.objects.create(name=name, farm=farm, breed=self.w["breed"], is_opening_balance=True,
                                         hatch_date=date(2026, 1, 1))


class EmptyInactiveFarmTests(Base):
    def setUp(self):
        super().setUp()
        self.off(self.b)

    def test_it_has_neither_birds_nor_eggs(self):
        self.assertEqual((farm_status.birds_on(self.b.pk), farm_status.has_eggs(self.b)), (0, False))
        for need in (farm_status.NEW, farm_status.BIRDS, farm_status.EGGS):
            self.assertNotIn(self.b.pk, farm_status.usable_farm_ids(need))

    def test_a_placement_and_a_move_into_it_are_refused_when_saved(self):
        placement = LayerPlacement(date=AFTER, flock=self.new_flock(self.b), kind="opening", shed=self.house,
                                   quantity=10)
        with self.assertRaisesMessage(ValidationError, "Second Farm is inactive, so nothing new can be sent there"):
            placement.full_clean()
        with self.assertRaisesMessage(ValidationError, "nothing new can be sent there"):
            self.transfer(100).full_clean()

    def test_chicks_cannot_be_received_for_a_flock_that_could_only_go_there(self):
        flock = self.new_flock(self.b)
        self.assertEqual(self.refused(LayerChickReceipt(flock=flock)), {"flock"})
        self.assertEqual(self.refused(LayerChickReceipt(flock=self.flock)), set())

    def test_every_kind_of_new_work_there_is_refused(self):
        for model in SHED_ENTRIES + (LayerEggInspection,):
            with self.subTest(model=model.__name__):
                self.assertEqual(self.refused(model(flock=self.flock, shed=self.house)), {"shed"})
        for model in EGG_WORK:
            with self.subTest(model=model.__name__):
                self.assertEqual(self.refused(model(farm=self.b)), {"farm"})
        self.assertEqual(self.refused(LayerEggTransfer(from_farm=self.a, to_farm=self.b)), {"to_farm"})
        self.assertEqual(self.refused(LayerEggTransfer(from_farm=self.b, to_farm=self.a)), {"from_farm"})

    def test_money_returns_expenses_and_closing_are_always_allowed(self):
        for model in ALWAYS:
            with self.subTest(model=model.__name__):
                self.assertEqual(self.refused(model()), set())
        self.assertIn(self.b.pk, self.offered(layer_forms.LayerCustomerReceiptForm, "farm"))

    def test_the_lists_leave_it_out(self):
        shed_lists = ((layer_forms.LayerPlacementForm, "shed"), (layer_forms.LayerDailyRecordForm, "shed"),
                      (layer_forms.LayerEggInspectionForm, "shed"), (layer_forms.LayerBirdTransferForm, "to_shed"),
                      (layer_forms.LayerBirdTransferForm, "from_shed"), (layer_forms.LayerEquipmentForm, "shed"),
                      (layer_forms.LayerShedSensorForm, "shed"))
        for form_class, field in shed_lists:
            with self.subTest(form=form_class.__name__, field=field):
                offered = self.offered(form_class, field)
                self.assertNotIn(self.house.pk, offered)
                self.assertIn(self.shed_a.pk, offered)
        farm_lists = ((layer_forms.LayerEggGradingForm, "farm"), (layer_forms.LayerEggPackingForm, "farm"),
                      (layer_forms.LayerEggSaleForm, "farm"), (layer_forms.LayerSalesOrderForm, "farm"),
                      (layer_forms.LayerStockVerificationForm, "farm"), (layer_forms.LayerEquipmentForm, "farm"),
                      (layer_forms.LayerEggTransferForm, "from_farm"), (layer_forms.LayerEggTransferForm, "to_farm"),
                      (layer_forms.LayerFlockForm, "farm"), (layer_forms.LayerShedForm, "farm"))
        for form_class, field in farm_lists:
            with self.subTest(form=form_class.__name__, field=field):
                self.assertNotIn(self.b.pk, self.offered(form_class, field))
        sheds = self.client.get(reverse("layer_shed_options"), {"flock": self.new_flock(self.b).pk}).json()["sheds"]
        self.assertEqual(sheds, [])


class InactiveFarmWithBirdsTests(Base):
    def setUp(self):
        super().setUp()
        self.move(2000)
        self.off(self.b)

    def test_the_birds_there_can_still_be_looked_after(self):
        self.file(self.entry(LayerDailyRecord, self.house, mortality=3, culls=0))
        self.file(self.entry(LayerFeedConsumption, self.house, item=self.w["feed"], quantity_kg=50))
        self.file(self.entry(LayerWeightRecord, self.house, sample_size=50, avg_weight_g=1500))
        self.file(self.entry(LayerEggCollection, self.house, round=self.w["morning"], good=100))
        self.assertEqual(self.live(self.house), 1997)

    def test_they_can_be_moved_out_but_no_more_can_come_in(self):
        self.move(500, source=self.house, target=self.shed_a, day=AFTER)
        self.assertEqual(self.live(self.house), 1500)
        with self.assertRaisesMessage(ValidationError, "nothing new can be sent there"):
            self.transfer(100, day=AFTER).full_clean()
        self.assertEqual(self.refused(LayerPlacement(flock=self.flock, shed=self.house)), {"shed"})

    def test_a_move_between_its_own_sheds_is_allowed(self):
        other = LayerShed.objects.create(farm=self.b, name="Second Brooder", capacity=5000, shed_type="brooder")
        self.move(100, source=self.house, target=other, day=AFTER)
        self.assertEqual(self.live(other), 100)

    def test_chicks_can_still_be_received_for_a_flock_also_on_an_active_farm(self):
        self.assertEqual(self.refused(LayerChickReceipt(flock=self.flock)), set())

    def test_the_lists_offer_its_sheds_for_that_work_only(self):
        for form_class, field in ((layer_forms.LayerDailyRecordForm, "shed"),
                                  (layer_forms.LayerBirdTransferForm, "from_shed"),
                                  (layer_forms.LayerBirdTransferForm, "to_shed")):
            self.assertIn(self.house.pk, self.offered(form_class, field))
        self.assertNotIn(self.house.pk, self.offered(layer_forms.LayerPlacementForm, "shed"))
        self.assertIn(self.b.pk, self.offered(layer_forms.LayerEggSaleForm, "farm"))
        self.assertNotIn(self.b.pk, self.offered(layer_forms.LayerFlockForm, "farm"))

    def test_switching_a_farm_off_says_what_is_still_there(self):
        LayerFarm.objects.filter(pk=self.b.pk).update(is_active=True)
        response = self.client.post(reverse("layer_farm_toggle_active", args=[self.b.pk]))
        said = " ".join(str(m) for m in get_messages(response.wsgi_request))
        self.assertIn("is now inactive", said)
        self.assertIn("Second Farm still has 2,000 birds", said)


class EggsLeftBehindTests(Base):
    """The first farm after its birds have all left: no birds, but 3,100 graded eggs in its store."""
    def setUp(self):
        super().setUp()
        self.record = self.file(self.entry(LayerDailyRecord, self.shed_a, day=BEFORE, mortality=4, culls=0))
        self.move(5996)
        self.off(self.a)

    def test_its_eggs_can_be_worked_on_but_its_empty_sheds_cannot(self):
        self.assertEqual((farm_status.birds_on(self.a.pk), farm_status.has_eggs(self.a)), (0, True))
        for model in EGG_WORK:
            with self.subTest(model=model.__name__):
                self.assertEqual(self.refused(model(farm=self.a)), set())
        self.assertEqual(self.refused(LayerEggInspection(flock=self.flock, shed=self.shed_a)), set())
        self.assertEqual(self.refused(LayerEggTransfer(from_farm=self.a, to_farm=self.b)), set())
        self.assertIn(self.a.pk, self.offered(layer_forms.LayerEggSaleForm, "farm"))
        self.assertNotIn(self.shed_a.pk, self.offered(layer_forms.LayerDailyRecordForm, "shed"))
        # Dated while the birds were still there, so only the farm rule stands in the way.
        with self.assertRaisesMessage(ValidationError, "has no birds left"):
            self.entry(LayerDailyRecord, self.shed_a, day=date(2026, 3, 13), mortality=1, culls=0).full_clean()

    def test_an_old_entry_there_can_still_be_corrected(self):
        record = LayerDailyRecord.objects.get(pk=self.record.pk)
        self.assertIn(self.shed_a.pk, self.offered(layer_forms.LayerDailyRecordForm, "shed", instance=record))
        record.mortality = 3
        workflow.amend(record, self.admin, "Counted again", record.save)
        self.assertEqual(LayerDailyRecord.objects.get(pk=record.pk).mortality, 3)
        self.assertEqual(self.live(self.shed_a), 1)

    def test_it_can_be_corrected_from_the_web_form(self):
        url = reverse("layer_daily_record_edit", args=[self.record.pk])
        self.assertContains(self.client.get(url), f'value="{self.shed_a.pk}" selected')
        response = self.client.post(url, {"date": BEFORE.isoformat(), "flock": self.flock.pk, "shed": self.shed_a.pk,
                                          "mortality": 2, "culls": 0, "amend_reason": "Counted again"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(LayerDailyRecord.objects.get(pk=self.record.pk).mortality, 2)

    def test_a_correction_cannot_move_an_entry_onto_an_inactive_farm_with_nothing(self):
        third = LayerFarm.objects.create(name="Third Farm", branch=self.w["branch"], is_active=False)
        elsewhere = LayerShed.objects.create(farm=third, name="Third House", capacity=100, shed_type="layer")
        record = LayerDailyRecord.objects.get(pk=self.record.pk)
        self.assertEqual(self.refused(record), set())
        record.shed = elsewhere
        self.assertEqual(self.refused(record), {"shed"})

    def test_a_posted_egg_entry_keeps_its_farm_even_once_the_eggs_are_gone(self):
        grading = LayerEggGrading.objects.filter(farm=self.a, status="posted").first()
        with mock.patch("layer.services.farm_status.has_eggs", return_value=False):
            self.assertNotIn(self.a.pk, self.offered(layer_forms.LayerEggGradingForm, "farm"))
            self.assertIn(self.a.pk, self.offered(layer_forms.LayerEggGradingForm, "farm", instance=grading))
            self.assertEqual(self.refused(grading), set())

    def test_the_stock_report_and_the_dashboard_still_show_its_eggs(self):
        rows = self.client.get(reverse("layer_egg_stock_report") + "?export=json").json()["rows"]
        self.assertIn(self.a.egg_store.name, [r[0] for r in rows])
        self.assertEqual(int(overview.dashboard(self.admin)["laying_cards"]["Graded eggs in stock"]), 3100)

    def test_the_phone_gets_a_saved_records_own_choices(self):
        url = f"{BASE}/docs/daily_record/options/shed"
        ids = lambda query: [o["value"] for o in self.client.get(url + query).json()["data"]]
        self.assertNotIn(self.shed_a.pk, ids(""))
        self.assertIn(self.shed_a.pk, ids(f"?record={self.record.pk}"))
        self.assertEqual(self.client.get(url + "?record=999999").status_code, 404)


class DraftsAndShedsTests(Base):
    def test_a_draft_saved_before_the_farm_was_switched_off_cannot_go_through(self):
        row = self.transfer(100)
        row.full_clean()
        row.save()
        self.off(self.b)
        with self.assertRaisesMessage(ValidationError, "nothing new can be sent there"):
            workflow.transition(row, "submit", self.admin)
        self.assertEqual(LayerBirdTransfer.objects.get(pk=row.pk).status, "draft")

    def test_a_submitted_one_cannot_be_posted_either(self):
        row = self.transfer(100)
        row.full_clean()
        row.save()
        row = workflow.transition(row, "submit", self.admin)
        self.off(self.b)
        with self.assertRaisesMessage(ValidationError, "nothing new can be sent there"):
            workflow.transition(row, "post", self.admin)
        self.assertEqual(self.live(self.house), 0)

    def test_a_placement_in_a_shed_since_switched_off_can_still_be_corrected(self):
        placement = LayerPlacement.objects.filter(shed=self.shed_a, status="posted").get()
        LayerShed.objects.filter(pk=self.shed_a.pk).update(is_active=False)
        placement = LayerPlacement.objects.get(pk=placement.pk)
        placement.full_clean()
        self.assertIn(self.shed_a.pk, self.offered(layer_forms.LayerPlacementForm, "shed", instance=placement))
        self.assertNotIn(self.shed_a.pk, self.offered(layer_forms.LayerPlacementForm, "shed"))


class SharedEggStoreTests(Base):
    def test_a_shared_stores_eggs_do_not_belong_to_a_farm_that_never_had_any(self):
        self.b.egg_store = self.a.egg_store
        self.b.is_active = False
        self.b.save()
        self.assertFalse(farm_status.has_eggs(self.b))
        self.assertNotIn(self.b.pk, farm_status.usable_farm_ids(farm_status.EGGS))
