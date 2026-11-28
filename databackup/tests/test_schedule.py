"""Nightly backups, removing old files, and noticing that none has run."""
import datetime
import os
from io import StringIO

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone

from alerthub.models import AlertRule, Notification
from databackup import pause, services
from databackup.models import BackupRun, BackupSettings
from databackup.tests.helpers import BackupSetup


def at(day, hour, minute=0):
    return timezone.make_aware(datetime.datetime(2030, 5, day, hour, minute))


class ScheduleBase(BackupSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.superuser()
        BackupSettings.objects.filter(pk=1).update(nightly_since=at(1, 12))

    def tick(self, now):
        # "now" is moved for the scheduler's decisions and for what it creates.
        from unittest import mock
        with mock.patch("django.utils.timezone.now", return_value=now):
            return services.tick(now)


class NightlyTests(ScheduleBase):
    def test_it_is_announced_the_warning_before_two_and_pauses_at_two(self):
        self.assertIsNone(self.tick(at(10, 1, 54)))
        run = self.tick(at(10, 1, 55))
        self.assertEqual((run.kind, run.status, run.keep_paused), (BackupRun.NIGHTLY, BackupRun.WAITING, False))
        self.assertEqual(run.starts_at, at(10, 2))
        self.assertEqual(run.scheduled_for, datetime.date(2030, 5, 10))

    def test_never_twice_for_one_night_even_after_it_was_cancelled(self):
        self.tick(at(10, 1, 55))
        services.cancel()
        self.assertIsNone(self.tick(at(10, 1, 57)))
        self.assertIsNone(self.tick(at(10, 2, 30)))
        self.assertEqual(BackupRun.objects.count(), 1)

    def test_a_late_scheduler_still_gives_the_full_warning(self):
        run = self.tick(at(10, 3, 10))
        self.assertEqual(run.starts_at, at(10, 3, 15))

    def test_too_late_is_left_for_the_next_night_so_the_working_day_is_not_paused(self):
        self.assertIsNone(self.tick(at(10, 4, 1)))
        self.assertIsNone(self.tick(at(10, 11)))
        self.assertEqual(BackupRun.objects.count(), 0)

    def test_a_time_just_after_midnight_is_warned_the_evening_before(self):
        BackupSettings.objects.filter(pk=1).update(nightly_time=datetime.time(0, 2))
        run = self.tick(at(10, 23, 57))
        self.assertEqual((run.starts_at, run.scheduled_for), (at(11, 0, 2), datetime.date(2030, 5, 11)))

    def test_switching_it_on_after_tonights_time_does_not_start_one_at_once(self):
        BackupSettings.objects.filter(pk=1).update(nightly_since=at(10, 3))
        self.assertIsNone(self.tick(at(10, 3, 1)))

    def test_switched_off_means_none(self):
        BackupSettings.objects.filter(pk=1).update(nightly_enabled=False)
        self.assertIsNone(self.tick(at(10, 1, 55)))
        self.assertIsNone(services.next_nightly())

    def test_it_waits_while_another_backup_is_running_and_while_entries_are_held(self):
        other = self.make_run(status=BackupRun.RUNNING, heartbeat_at=at(10, 1, 55))
        BackupRun.objects.filter(pk=other.pk).update(starts_at=at(10, 1, 50))
        self.assertIsNone(self.tick(at(10, 1, 55)))
        BackupRun.objects.filter(pk=other.pk).update(status=BackupRun.SUCCESS)
        self.assertIsNotNone(self.tick(at(10, 2, 20)))

    def test_one_that_cannot_run_is_recorded_as_failed_without_pausing_anyone(self):
        with self.settings(BACKUP_PASSPHRASE=""):
            run = self.tick(at(10, 1, 55))
        self.assertEqual(run.status, BackupRun.FAILED)
        self.assertIn("BACKUP_PASSPHRASE", run.error)
        self.assertEqual(pause.current().phase, pause.IDLE)
        self.assertEqual(Notification.objects.filter(rule__rule_key="system.backup_failed").count(), 1)
        self.assertIsNone(self.tick(at(10, 1, 58)))                 # once, not every look

    def test_the_command_looks_once_and_says_it_has_been(self):
        call_command("backup_scheduler", "--once", stdout=StringIO())
        self.assertIsNotNone(BackupSettings.load().scheduler_seen_at)


class OldFileTests(ScheduleBase):
    def stored(self, age_days, name):
        run = self.make_run(age_days=age_days, file_name=name)
        with open(os.path.join(self.folder, name), "wb") as out:
            out.write(b"x")
        return run

    def test_files_older_than_the_period_go_and_the_history_stays(self):
        old, recent = self.stored(40, "old.htbk"), self.stored(2, "recent.htbk")
        self.assertEqual(services.prune(), 1)
        old.refresh_from_db()
        recent.refresh_from_db()
        self.assertIsNotNone(old.removed_at)
        self.assertFalse(old.downloadable)
        self.assertTrue(recent.downloadable)
        self.assertEqual(os.listdir(self.folder), ["recent.htbk"])

    def test_the_newest_good_backup_is_kept_however_old(self):
        self.stored(90, "older.htbk")
        newest = self.stored(60, "newest.htbk")
        self.make_run(status=BackupRun.FAILED, age_days=1)
        services.prune()
        newest.refresh_from_db()
        self.assertTrue(newest.downloadable)
        self.assertEqual(os.listdir(self.folder), ["newest.htbk"])

    def test_half_written_files_left_by_a_killed_process_are_cleared_after_a_day(self):
        for name in (".partial-1-old", ".partial-2-new", "keep.htbk"):
            with open(os.path.join(self.folder, name), "wb"):
                pass
        two_days_ago = timezone.now().timestamp() - 2 * 86400
        os.utime(os.path.join(self.folder, ".partial-1-old"), (two_days_ago, two_days_ago))
        os.utime(os.path.join(self.folder, "keep.htbk"), (two_days_ago, two_days_ago))
        services.prune()
        self.assertEqual(sorted(os.listdir(self.folder)), [".partial-2-new", "keep.htbk"])


class MissedTests(ScheduleBase):
    def test_a_day_and_more_without_a_good_backup_is_missed(self):
        now = timezone.now()
        BackupSettings.objects.filter(pk=1).update(nightly_since=now - datetime.timedelta(hours=27))
        self.assertIsNotNone(services.missed_nightly())
        self.make_run()
        self.assertIsNone(services.missed_nightly())

    def test_newly_switched_on_or_switched_off_is_not_missed(self):
        BackupSettings.objects.filter(pk=1).update(nightly_since=timezone.now())
        self.assertIsNone(services.missed_nightly())
        BackupSettings.objects.filter(pk=1).update(
            nightly_enabled=False, nightly_since=timezone.now() - datetime.timedelta(days=9))
        self.assertIsNone(services.missed_nightly())

    def test_the_alert_scan_raises_it_once_a_day(self):
        from alerthub.services import scan
        BackupSettings.objects.filter(pk=1).update(nightly_since=timezone.now() - datetime.timedelta(days=3))
        rule = AlertRule.objects.get(rule_key="system.backup_failed")
        self.assertTrue(rule.is_active)
        scan(rule_key="system.backup_failed")
        scan(rule_key="system.backup_failed")
        self.assertEqual(list(Notification.objects.filter(rule=rule).values_list("title", flat=True)),
                         ["No Recent Backup"])
