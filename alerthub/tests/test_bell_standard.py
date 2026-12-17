"""The bell behaves like any app's: looking clears the number, old alerts drop
off, and a Clear can be undone."""
from __future__ import annotations

from datetime import timedelta

from django.utils import timezone

from alerthub.constants import AlertStatus, Priority
from alerthub.engine import raise_alert, unread_count
from alerthub.models import NotificationRecipient
from alerts.models import Alert, AuditLog

from .test_scoping import ScopeTestCase

API = "/api/alerthub/notifications/"


class BellBase(ScopeTestCase):
    def setUp(self):
        self.rule = self.make_rule()
        self.client.force_login(self.user_a)

    def alert(self, title="Feed low", priority=Priority.MEDIUM, age=0, read_ago=None,
              status=AlertStatus.OPEN):
        """One alert in user_a's bell, ``age`` days old."""
        alert = raise_alert(self.rule, title=title, dedupe_key=title,
                            branch=self.branch_a, farm=self.farm_a)
        alert.priority, alert.status = priority, status
        alert.save(update_fields=["priority", "status"])
        now = timezone.now()
        changes = {"created_at": now - timedelta(days=age)}
        if read_ago is not None:
            changes.update(is_read=True, read_at=now - timedelta(days=read_ago))
        NotificationRecipient.objects.filter(notification=alert, user=self.user_a).update(**changes)
        return alert

    def titles(self, query=""):
        return sorted(row["title"] for row in self.client.get(API + query).json()["results"])

    def count(self):
        return self.client.get(API + "unread_count/").json()["unread"]


class NumberTests(BellBase):
    def test_looking_clears_the_number_and_marks_nothing_read(self):
        self.alert("One")
        self.alert("Two")
        self.assertEqual(self.count(), 2)
        self.assertEqual(self.client.post(API + "seen/").json()["unread"], 0)
        self.assertEqual(self.count(), 0)
        self.assertFalse(NotificationRecipient.objects.filter(user=self.user_a, is_read=True).exists())

    def test_only_what_arrives_afterwards_is_counted(self):
        self.alert("One")
        self.client.post(API + "seen/")
        self.alert("Two")
        self.assertEqual(self.count(), 1)

    def test_opening_the_list_counts_as_looking(self):
        self.alert("One")
        self.assertEqual(self.titles(), ["One"])
        self.assertEqual(self.count(), 0)

    def test_a_later_page_and_the_dropdown_s_data_do_not(self):
        self.alert("One")
        self.client.get(API + "recent/")
        self.client.get(API + "summary/")
        self.assertEqual(self.count(), 1)

    def test_looking_leaves_no_trail_in_the_audit_log(self):
        self.alert("One")
        self.client.post(API + "seen/")
        logs, alerts = AuditLog.objects.count(), Alert.objects.count()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(API + "seen/")
            self.client.get(API)
        self.assertEqual((AuditLog.objects.count(), Alert.objects.count()), (logs, alerts))

    def test_one_person_looking_leaves_another_s_number(self):
        self.alert("One")
        before = unread_count(self.user_all)
        self.client.post(API + "seen/")
        self.assertEqual(unread_count(self.user_all), before)


class AgeTests(BellBase):
    def make(self):
        self.alert("fresh")
        self.alert("read yesterday", age=3, read_ago=1)
        self.alert("read long ago", age=20, read_ago=8)
        self.alert("unread a month", age=31)
        self.alert("old critical", priority=Priority.CRITICAL, age=90, read_ago=80)
        self.alert("old high", priority=Priority.HIGH, age=60)
        self.alert("old high resolved", priority=Priority.HIGH, age=60, status=AlertStatus.RESOLVED)

    KEPT = ["fresh", "old critical", "old high", "read yesterday"]
    EVERYTHING = sorted(KEPT + ["old high resolved", "read long ago", "unread a month"])

    def test_old_alerts_drop_off_the_list_but_open_serious_ones_stay(self):
        self.make()
        self.assertEqual(self.titles(), self.KEPT)

    def test_the_centre_and_history_keep_everything(self):
        self.make()
        self.assertEqual(self.titles("?all=1"), self.EVERYTHING)

    def test_the_dropdown_drops_them_too(self):
        self.make()
        rows = self.client.get(API + "recent/").json()["results"]
        self.assertEqual(sorted(r["title"] for r in rows), ["fresh", "old high"])

    def test_the_number_leaves_them_out(self):
        self.make()
        self.assertEqual(self.count(), 2)  # fresh, old high


class UndoTests(BellBase):
    def test_a_cleared_alert_comes_back(self):
        alert = self.alert("One")
        self.client.post(f"{API}{alert.pk}/dismiss/")
        self.assertEqual(self.titles(), [])
        self.assertTrue(self.client.post(f"{API}{alert.pk}/restore/").json()["ok"])
        self.assertEqual(self.titles(), ["One"])

    def test_it_comes_back_as_it_was_read_or_unread(self):
        unread, read = self.alert("unread"), self.alert("read", read_ago=1)
        for alert in (unread, read):
            self.client.post(f"{API}{alert.pk}/dismiss/")
            self.client.post(f"{API}{alert.pk}/restore/")
        state = dict(NotificationRecipient.objects.filter(user=self.user_a)
                     .values_list("notification__title", "is_read"))
        self.assertEqual(state, {"unread": False, "read": True})

    def test_nobody_restores_another_person_s(self):
        alert = self.alert("One")
        self.client.post(f"{API}{alert.pk}/dismiss/")
        self.client.force_login(self.user_all)
        self.assertFalse(self.client.post(f"{API}{alert.pk}/restore/").json()["ok"])
        self.assertTrue(NotificationRecipient.objects.get(
            notification=alert, user=self.user_a).is_dismissed)

    def test_nonsense_restores_nothing(self):
        self.assertFalse(self.client.post(f"{API}abc/restore/").json()["ok"])
