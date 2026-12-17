"""An alert closes by itself once its problem has gone, and never otherwise."""
from __future__ import annotations

from datetime import timedelta
from unittest import mock

from django.utils import timezone

from alerthub import closing, detectors
from alerthub.constants import AlertStatus
from alerthub.engine import raise_alert, unread_count
from alerthub.models import AlertAction, Notification, NotificationRecipient
from alerthub.services import scan

from .test_scoping import ScopeTestCase

STATE = "inventory.low_stock"
EVENT = "production.high_mortality"
DATED = "production.daily_entry_missing"


class ClosingBase(ScopeTestCase):
    def setUp(self):
        detectors.autodiscover()
        self.found = []  # dedupe keys the fake check reports
        self.rule = self.make_rule(rule_key=STATE)

    def make_rule(self, **kwargs):
        # A real rule waits before repeating itself; with no wait, a problem
        # that is still there is raised as a second alert on every scan.
        return super().make_rule(**{"cooldown_hours": 24, **kwargs})

    def check(self, rule):
        for key in self.found:
            raise_alert(rule, title=key, dedupe_key=key, branch=self.branch_a, farm=self.farm_a)

    def scan(self, rule=None, check=None):
        rule = rule or self.rule
        with mock.patch.dict(detectors.REGISTRY, {rule.rule_key: check or self.check}):
            return scan(rule_id=rule.pk)

    def later(self):
        """So the next scan sees what is there as older than itself."""
        Notification.objects.update(created_at=timezone.now() - timedelta(days=3))

    def status(self, key):
        return Notification.objects.get(dedupe_key=key).status


class ClosingTests(ClosingBase):
    def test_a_problem_that_has_gone_is_closed_and_the_rest_stay(self):
        self.found = ["a", "b"]
        self.scan()
        self.later()
        self.found = ["b"]
        result = self.scan()
        self.assertEqual(result.closed, 1)
        self.assertEqual((self.status("a"), self.status("b")),
                         (AlertStatus.RESOLVED, AlertStatus.OPEN))

    def test_closing_says_why_and_takes_it_off_the_number(self):
        self.found = ["a"]
        self.scan()
        self.later()
        self.assertEqual(unread_count(self.user_a), 1)
        self.found = []
        self.scan()
        action = AlertAction.objects.get()
        self.assertEqual((action.actor, action.action, action.note),
                         (None, AlertAction.RESOLVED, closing.NOTE))
        self.assertEqual(unread_count(self.user_a), 0)
        self.assertFalse(NotificationRecipient.objects.filter(is_read=False).exists())

    def test_one_somebody_had_taken_up_closes_too(self):
        self.found = ["a"]
        self.scan()
        Notification.objects.update(status=AlertStatus.IN_PROGRESS)
        self.later()
        self.found = []
        self.scan()
        self.assertEqual(self.status("a"), AlertStatus.RESOLVED)

    def test_something_that_happened_is_never_closed(self):
        rule = self.make_rule(rule_key=EVENT, name="deaths")
        self.found = ["a"]
        self.scan(rule)
        self.later()
        self.found = []
        self.scan(rule)
        self.assertEqual(self.status("a"), AlertStatus.OPEN)

    def test_a_check_that_fails_closes_nothing(self):
        self.found = ["a"]
        self.scan()
        self.later()

        def broken(rule):
            raise RuntimeError("boom")

        self.scan(check=broken)
        self.assertEqual(self.status("a"), AlertStatus.OPEN)

    def test_a_check_that_could_not_look_closes_nothing(self):
        self.found = ["a"]
        self.scan()
        self.later()
        self.scan(check=lambda rule: closing.cannot_judge())
        self.assertEqual(self.status("a"), AlertStatus.OPEN)

    def test_a_held_subject_stays(self):
        self.found = ["a"]
        self.scan()
        self.later()
        self.scan(check=lambda rule: closing.hold("a"))
        self.assertEqual(self.status("a"), AlertStatus.OPEN)

    def test_another_rule_s_alerts_are_left_alone(self):
        other = self.make_rule(rule_key=STATE, name="other")
        self.found = ["a"]
        self.scan(other)
        self.later()
        self.found = []
        self.scan(self.rule)
        self.assertEqual(self.status("a"), AlertStatus.OPEN)

    def test_yesterday_s_reminder_gives_way_to_today_s(self):
        rule = self.make_rule(rule_key=DATED, name="entries")
        self.found = ["1:entry_missing:7:2026-12-16", "1:entry_missing:8:2026-12-16"]
        self.scan(rule)
        Notification.objects.filter(dedupe_key__contains=":8:").update(
            status=AlertStatus.ACKNOWLEDGED)
        self.later()
        self.found = ["1:entry_missing:7:2026-12-17", "1:entry_missing:8:2026-12-17"]
        self.scan(rule)
        self.assertEqual(self.status("1:entry_missing:7:2026-12-16"), AlertStatus.RESOLVED)
        # Somebody has that one in hand and the batch is still silent.
        self.assertEqual(self.status("1:entry_missing:8:2026-12-16"), AlertStatus.ACKNOWLEDGED)

    def test_one_the_rule_stopped_covering_does_not_claim_to_be_solved(self):
        self.found = ["a"]
        self.scan()
        self.later()
        self.rule.notify_branches.set([self.branch_b])
        self.found = []
        self.scan()
        self.assertEqual(AlertAction.objects.get().note, closing.NOTE_NOT_WATCHED)

    def test_every_listed_rule_has_a_check(self):
        self.assertEqual(closing.CLOSES_ITSELF - set(detectors.REGISTRY), set())
        self.assertEqual(closing.DATED - closing.CLOSES_ITSELF, set())
