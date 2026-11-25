"""Standards lookup by date, stage, readiness advice and the vaccination due list."""
from datetime import date, timedelta
from decimal import Decimal

from django.test import TestCase

from layer import workflow
from layer.models import (LayerBreed, LayerFlock, LayerHealthEvent, LayerProductionStandard,
                          LayerProductionStandardLine, LayerVaccinationSchedule, LayerWeightRecord)
from layer.services import rearing
from layer.services.standards import line_for, standard_for, variance_pct
from layer.tests.factories import housed_world, post

HATCH = date(2026, 3, 1)           # flock hatch date used throughout; housed 2 March


def make_standard(breed, version_eff, status="active", weeks=None, **header):
    std = LayerProductionStandard.objects.create(breed=breed, effective_from=version_eff, status=status, **header)
    for wk, body, feed in (weeks or [(10, 770, 55), (16, 1280, 79)]):
        LayerProductionStandardLine.objects.create(standard=std, age_weeks=wk, body_weight_g=body,
                                                   feed_g_per_bird_day=feed, cum_mortality_pct=Decimal("0.4"),
                                                   lighting_hours=10)
    return std


class StandardLookupTests(TestCase):
    def setUp(self):
        self.breed = LayerBreed.objects.create(name="Hy-Line")

    def test_the_version_in_force_depends_on_the_date(self):
        v1 = make_standard(self.breed, date(2026, 1, 1), status="retired")
        v2 = make_standard(self.breed, date(2026, 9, 1), status="active")
        self.assertEqual(standard_for(self.breed, date(2026, 5, 1)), v1)       # last spring still reads v1
        self.assertEqual(standard_for(self.breed, date(2026, 10, 1)), v2)
        self.assertIsNone(standard_for(self.breed, date(2025, 12, 31)))        # before any version existed

    def test_a_draft_is_never_in_force(self):
        make_standard(self.breed, date(2026, 1, 1), status="draft")
        self.assertIsNone(standard_for(self.breed, date(2026, 6, 1)))

    def test_without_an_effective_date_the_activation_date_counts(self):
        from django.utils import timezone
        std = LayerProductionStandard.objects.create(breed=self.breed, status="active",
                                                     activated_at=timezone.now())
        self.assertEqual(standard_for(self.breed, date.today()), std)
        self.assertIsNone(standard_for(self.breed, date.today() - timedelta(days=30)))

    def test_a_week_with_no_row_borrows_the_nearest_earlier_one_but_not_a_distant_one(self):
        std = make_standard(self.breed, date(2026, 1, 1), weeks=[(10, 770, 55), (16, 1280, 79)])
        self.assertEqual(line_for(std, 10).body_weight_g, 770)
        self.assertEqual(line_for(std, 12).body_weight_g, 770)                 # two weeks past week 10
        self.assertIsNone(line_for(std, 14))                                   # four weeks past: too far
        self.assertIsNone(line_for(std, 5))
        self.assertIsNone(line_for(None, 10))

    def test_variance_is_percent_of_target_and_none_when_it_cannot_be_said(self):
        self.assertEqual(variance_pct(Decimal("693"), Decimal("770")), Decimal("-10.0"))
        self.assertEqual(variance_pct(Decimal("55.8"), Decimal("55")), Decimal("1.5"))
        self.assertIsNone(variance_pct(None, 770))
        self.assertIsNone(variance_pct(700, 0))


class StageAndReadinessTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]
        self.flock = self.w["flock"]
        self.flock.hatch_date = HATCH
        self.flock.save()
        self.std = make_standard(self.w["breed"], date(2026, 1, 1), brooding_weeks=6, laying_start_week=18,
                                 transfer_age_weeks=16, min_uniformity_pct=80, weight_tolerance_pct=10)

    def at(self, weeks):
        return HATCH + timedelta(weeks=weeks)

    def test_stage_follows_the_standards_own_thresholds(self):
        self.assertEqual(rearing.stage(self.flock, self.at(3)), "Brooding")
        self.assertEqual(rearing.stage(self.flock, self.at(6)), "Growing")
        self.assertEqual(rearing.stage(self.flock, self.at(17)), "Growing")
        self.assertEqual(rearing.stage(self.flock, self.at(18)), "Laying")

    def test_a_new_version_changes_the_stage_from_its_date_and_not_before(self):
        # v2 stretches brooding to 20 weeks, effective mid-April. Week 6 (12 Apr) is
        # still read under v1; week 7 (19 Apr) is read under v2.
        make_standard(self.w["breed"], date(2026, 4, 15), brooding_weeks=20)
        self.assertEqual(rearing.stage(self.flock, date(2026, 4, 12)), "Growing")
        self.assertEqual(rearing.stage(self.flock, date(2026, 4, 19)), "Brooding")

    def test_stage_falls_back_to_defaults_when_no_standard_applies(self):
        other = LayerFlock.objects.create(name="NOSTD", farm=self.w["farm"], breed=LayerBreed.objects.create(name="X"),
                                          hatch_date=HATCH)
        self.assertEqual(rearing.stage(other, self.at(3)), "Brooding")
        self.assertEqual(rearing.stage(other, self.at(10)), "Growing")

    def weigh(self, day, avg, uniformity):
        return post(LayerWeightRecord.objects.create(
            date=day, flock=self.flock, shed=self.w["shed_a"], sample_size=100, avg_weight_g=avg,
            uniformity_pct=uniformity), self.admin)

    def checks(self, as_of):
        return {c["label"]: c for c in rearing.readiness(self.flock, as_of)["checks"]}

    def test_ready_when_old_enough_on_weight_uniform_and_vaccinated(self):
        self.weigh(self.at(16), 1250, 84)
        r = rearing.readiness(self.flock, self.at(16))
        self.assertTrue(r["ready"], r["checks"])

    def test_each_check_can_fail_on_its_own(self):
        self.weigh(self.at(10), 700, 84)                                       # 9.1% under 770: inside tolerance
        c = self.checks(self.at(10))
        self.assertFalse(c["Age"]["ok"])                                       # only 10 weeks
        self.assertTrue(c["Body weight"]["ok"])
        self.assertTrue(c["Uniformity"]["ok"])

        self.weigh(self.at(11), 600, 70)                                       # 22% under (week 11 borrows week 10), ragged flock
        c = self.checks(self.at(11))
        self.assertFalse(c["Body weight"]["ok"])
        self.assertFalse(c["Uniformity"]["ok"])
        self.assertIn("-22", c["Body weight"]["detail"])

    def test_no_weight_yet_fails_weight_and_uniformity_with_a_reason(self):
        c = self.checks(self.at(16))
        self.assertFalse(c["Body weight"]["ok"])
        self.assertEqual(c["Body weight"]["detail"], "No weight record yet.")
        self.assertFalse(c["Uniformity"]["ok"])

    def test_an_overdue_vaccination_holds_the_flock_back(self):
        LayerVaccinationSchedule.objects.create(name="Pox", age_days=56)
        self.weigh(self.at(16), 1250, 84)
        c = self.checks(self.at(16))
        self.assertFalse(c["Vaccinations"]["ok"])
        self.assertIn("Pox", c["Vaccinations"]["detail"])

    def test_without_a_standard_readiness_says_so_instead_of_guessing(self):
        other = LayerFlock.objects.create(name="NOSTD", farm=self.w["farm"],
                                          breed=LayerBreed.objects.create(name="Y"), hatch_date=HATCH)
        r = rearing.readiness(other, self.at(16))
        self.assertFalse(r["ready"])
        self.assertIn("No production standard", r["checks"][0]["detail"])

    def test_readiness_only_advises_it_changes_nothing(self):
        before = (self.flock.live_birds(), LayerFlock.objects.get(pk=self.flock.pk).status)
        rearing.readiness(self.flock, self.at(16))
        rearing.summary(self.flock, self.at(16))
        self.assertEqual(before, (self.flock.live_birds(), LayerFlock.objects.get(pk=self.flock.pk).status))


class VaccinationDueTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]
        self.flock = self.w["flock"]
        self.flock.hatch_date = HATCH
        self.flock.save()

    def sched(self, name, age, **kw):
        return LayerVaccinationSchedule.objects.create(name=name, age_days=age, **kw)

    def due(self, day):
        return {r["schedule"].name: r for r in rearing.vaccinations_due(self.flock, day)}

    def test_status_runs_upcoming_then_due_then_overdue(self):
        self.sched("ND", 14)
        day14 = HATCH + timedelta(days=14)
        self.assertEqual(self.due(day14 - timedelta(days=3))["ND"]["status"], "upcoming")
        self.assertEqual(self.due(day14)["ND"]["status"], "due")
        self.assertEqual(self.due(day14 + timedelta(days=3))["ND"]["status"], "due")        # inside the grace
        late = self.due(day14 + timedelta(days=4))["ND"]
        self.assertEqual((late["status"], late["days_late"]), ("overdue", 4))
        self.assertEqual(late["due_date"], day14)

    def test_beyond_a_week_ahead_is_not_listed_yet(self):
        self.sched("Later", 40)
        self.assertNotIn("Later", self.due(HATCH + timedelta(days=20)))

    def test_a_posted_vaccination_checks_the_schedule_off(self):
        sc = self.sched("ND", 14)
        post(LayerHealthEvent.objects.create(
            date=date(2026, 3, 15), flock=self.flock, shed=self.w["shed_a"], kind="vaccination", schedule=sc,
            item=self.w["vaccine"], quantity=2, birds_treated=1000), self.admin)
        self.assertNotIn("ND", self.due(HATCH + timedelta(days=30)))

    def test_a_draft_or_cancelled_vaccination_does_not_count(self):
        sc = self.sched("ND", 14)
        LayerHealthEvent.objects.create(date=date(2026, 3, 15), flock=self.flock, shed=self.w["shed_a"],
                                        kind="vaccination", schedule=sc, item=self.w["vaccine"], quantity=2,
                                        birds_treated=1000)
        self.assertIn("ND", self.due(HATCH + timedelta(days=30)))

    def test_vaccinations_before_the_flock_was_housed_are_not_its_to_catch_up(self):
        self.sched("Hatchery Marek", 0)
        self.sched("Day 7", 7)
        due = self.due(HATCH + timedelta(days=20))
        self.assertNotIn("Hatchery Marek", due)              # housed on day 1
        self.assertIn("Day 7", due)

    def test_breed_specific_and_inactive_schedules(self):
        other = LayerBreed.objects.create(name="Other breed")
        self.sched("Mine only", 10, breed=self.w["breed"])
        self.sched("Theirs", 10, breed=other)
        self.sched("Retired", 10, is_active=False)
        names = set(self.due(HATCH + timedelta(days=12)))
        self.assertEqual(names, {"Mine only"})

    def test_a_flock_with_no_hatch_date_counts_from_its_first_placement(self):
        self.flock.hatch_date = None
        self.flock.save()
        self.sched("ND", 14)
        rows = rearing.vaccinations_due(self.flock, date(2026, 3, 20))
        self.assertEqual([r["schedule"].name for r in rows], ["ND"])            # counted from the placement date
        self.assertEqual(rows[0]["due_date"], date(2026, 3, 16))


class FlockStatusProtectionTests(TestCase):
    def test_a_stale_copy_cannot_write_its_old_status_back(self):
        w = housed_world()
        stale = LayerFlock.objects.get(pk=w["flock"].pk)
        self.assertEqual(stale.status, "active")
        LayerFlock.objects.filter(pk=stale.pk).update(status="closed")       # the services move status this way
        stale.remarks = "edited from an old copy"
        stale.save()
        fresh = LayerFlock.objects.get(pk=stale.pk)
        self.assertEqual(fresh.status, "closed")                              # not reverted to active
        self.assertEqual(fresh.remarks, "Edited From An Old Copy")            # the edit lands (remarks are Title-Cased ERP-wide)

    def test_a_flock_placed_after_it_was_loaded_stays_active_when_saved(self):
        w = housed_world()
        flock = w["flock"]            # loaded before the placement was posted in this fixture
        flock.hatch_date = HATCH
        flock.save()
        self.assertEqual(LayerFlock.objects.get(pk=flock.pk).status, "active")
