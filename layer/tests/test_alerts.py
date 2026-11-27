"""Layer alerts: high mortality, hen-day below the standard, feed off the standard.

They plug into the existing alert hub (catalogue + detector + the engine's cooldown and audience),
so these tests pin down what is Layer's own: the figures, that nothing is said without a standard to
compare with, and that a user limited to other Layer units is not told.
"""
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group
from django.test import TestCase
from django.utils import timezone

from alerthub import detectors
from alerthub.catalog import BY_KEY, supported_keys
from alerthub.models import AlertRule, Notification, NotificationRecipient
from alerthub.services import scan
from layer.models import (LayerBranchAccess, LayerDailyRecord, LayerEggCollection, LayerFeedConsumption,
                          LayerProductionStandard, LayerProductionStandardLine)
from layer.tests.factories import egg_world, make_branch, plain_user, post

DAY = date(2026, 3, 10)


class AlertBase(TestCase):
    def setUp(self):
        self.w = egg_world(feed_kg=2000)
        self.admin = self.w["admin"]
        self.group = Group.objects.create(name="Layer managers")
        self.manager = plain_user("manager", [self.group])

    def rule(self, key, threshold=None):
        spec = BY_KEY[key]
        rule = AlertRule.objects.create(
            name=spec.label, rule_key=key, priority=spec.priority, is_active=True,
            threshold=threshold if threshold is not None else spec.threshold.default,
            operator=spec.threshold.operator)
        rule.notify_groups.set([self.group])
        return rule

    def scan(self, key):
        # The detectors read "today"; hold it at the documents' date.
        with mock.patch("django.utils.timezone.localdate", return_value=DAY):
            return scan(rule_key=key)

    def told(self, key):
        return Notification.objects.filter(rule_key=key)

    def standard(self, hen_day="90", feed="40"):
        std = LayerProductionStandard.objects.create(
            breed=self.w["breed"], name="Guide", status=LayerProductionStandard.ACTIVE,
            activated_at=timezone.now(), effective_from=date(2026, 1, 1))
        for week in range(0, 5):
            LayerProductionStandardLine.objects.create(
                standard=std, age_weeks=week, hen_day_pct=Decimal(hen_day), feed_g_per_bird_day=Decimal(feed))
        return std

    def record(self, dead):
        return post(LayerDailyRecord.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], mortality=dead, culls=0), self.admin)

    def collect(self, eggs):
        return post(LayerEggCollection.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], round=self.w["morning"], good=eggs), self.admin)

    def feed(self, kg):
        return post(LayerFeedConsumption.objects.create(
            date=DAY, flock=self.w["flock"], shed=self.w["shed_a"], item=self.w["feed"], quantity_kg=Decimal(kg)),
            self.admin)


class CatalogueTests(AlertBase):
    def test_the_rules_are_catalogued_and_have_detectors(self):
        detectors.autodiscover()
        for key in ("layer.high_mortality", "layer.low_hen_day", "layer.feed_off_standard"):
            with self.subTest(rule=key):
                self.assertIn(key, supported_keys())
                self.assertIn(key, detectors.REGISTRY)
        self.assertEqual(detectors.missing_detectors(), [])


class MortalityAlertTests(AlertBase):
    KEY = "layer.high_mortality"

    def test_a_bad_day_raises_an_alert_with_the_figures(self):
        self.rule(self.KEY)
        self.record(20)                                   # 20 of 6,000 = 0.333%
        self.assertEqual(self.scan(self.KEY).failed, [])
        n = self.told(self.KEY).get()
        self.assertEqual(n.priority, "critical")
        self.assertIn("20 bird(s) died", n.message)
        self.assertIn("0.333%", n.message)
        self.assertEqual(n.object_display, self.w["flock"].name)
        self.assertTrue(NotificationRecipient.objects.filter(notification=n, user=self.manager).exists())

    def test_an_ordinary_day_raises_nothing(self):
        self.rule(self.KEY)
        self.record(3)                                    # 0.05%
        self.scan(self.KEY)
        self.assertFalse(self.told(self.KEY).exists())

    def test_the_same_day_is_not_alerted_twice(self):
        self.rule(self.KEY)
        self.record(20)
        self.scan(self.KEY)
        self.scan(self.KEY)
        self.assertEqual(self.told(self.KEY).count(), 1)

    def test_the_threshold_is_the_rules_own(self):
        self.rule(self.KEY, threshold=Decimal("1.0"))
        self.record(20)
        self.scan(self.KEY)
        self.assertFalse(self.told(self.KEY).exists())

    def test_a_user_limited_to_other_layer_units_is_not_told(self):
        self.rule(self.KEY)
        other_group = Group.objects.create(name="Other unit")
        outsider = plain_user("outsider", [self.group, other_group])
        LayerBranchAccess.objects.create(group=other_group).branches.add(make_branch())
        insider_group = Group.objects.create(name="This unit")
        insider = plain_user("insider", [self.group, insider_group])
        LayerBranchAccess.objects.create(group=insider_group).branches.add(self.w["branch"])
        self.record(20)
        self.scan(self.KEY)
        told = set(NotificationRecipient.objects.filter(notification__rule_key=self.KEY).values_list("user__username", flat=True))
        self.assertIn("insider", told)
        self.assertIn("manager", told)                    # no unit limit at all: sees every unit
        self.assertNotIn("outsider", told)


class HenDayAlertTests(AlertBase):
    KEY = "layer.low_hen_day"

    def test_laying_well_under_the_standard_raises_an_alert(self):
        self.rule(self.KEY)
        self.standard(hen_day="90")
        self.collect(1800)                                # about 30% hen-day
        self.assertEqual(self.scan(self.KEY).failed, [])
        n = self.told(self.KEY).get()
        self.assertIn("under the standard's 90", n.message)
        self.assertGreater(n.measured_value, Decimal("50"))

    def test_laying_at_the_standard_raises_nothing(self):
        self.rule(self.KEY)
        self.standard(hen_day="30")
        self.collect(1800)
        self.scan(self.KEY)
        self.assertFalse(self.told(self.KEY).exists())

    def test_without_a_standard_nothing_is_said(self):
        self.rule(self.KEY)
        self.collect(1800)
        self.scan(self.KEY)
        self.assertFalse(self.told(self.KEY).exists())


class FeedAlertTests(AlertBase):
    KEY = "layer.feed_off_standard"

    def test_eating_far_above_the_standard_raises_an_alert(self):
        self.rule(self.KEY)
        self.standard(feed="40")
        self.feed(420)                                    # 70 g per bird against 40
        self.assertEqual(self.scan(self.KEY).failed, [])
        n = self.told(self.KEY).get()
        self.assertIn("above the standard's 40", n.message)

    def test_eating_far_below_the_standard_raises_an_alert_too(self):
        self.rule(self.KEY)
        self.standard(feed="40")
        self.feed(120)                                    # 20 g per bird
        self.scan(self.KEY)
        self.assertIn("below", self.told(self.KEY).get().message)

    def test_eating_close_to_the_standard_raises_nothing(self):
        self.rule(self.KEY)
        self.standard(feed="40")
        self.feed(250)                                    # about 41.7 g
        self.scan(self.KEY)
        self.assertFalse(self.told(self.KEY).exists())

    def test_without_a_standard_nothing_is_said(self):
        self.rule(self.KEY)
        self.feed(420)
        self.scan(self.KEY)
        self.assertFalse(self.told(self.KEY).exists())
