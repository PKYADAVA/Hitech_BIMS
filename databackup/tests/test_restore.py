"""Restore tests: that a real backup restores and matches, that a bad one is caught, and that nothing but a
check's own temporary database is ever created or removed."""
import datetime
import hashlib
import os
import unittest
from unittest import mock

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from alerthub.models import AlertRule, Notification
from broiler.models import Region
from databackup import crypto, restoretest, runner, services
from databackup.models import BackupEvent, BackupRun, PauseState, RestoreTest
from databackup.tests.helpers import PASSPHRASE, BackupSetup
from databackup.tests.test_real_backup import TOOLS, other_connection


def database_exists(name):
    with connection.cursor() as cursor:
        cursor.execute("SELECT count(*) FROM pg_database WHERE datname = %s", [name])
        return cursor.fetchone()[0] == 1


def temporary_databases():
    with connection.cursor() as cursor:
        cursor.execute("SELECT datname FROM pg_database WHERE datname ~ '^htb_restore_test_'")
        return {row[0] for row in cursor.fetchall()}


@unittest.skipUnless(TOOLS, "pg_dump and pg_restore are needed")
class RealRestoreTests(BackupSetup, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.superuser()
        PauseState.objects.get_or_create(pk=1)
        AlertRule.objects.get_or_create(rule_key="system.backup_failed", defaults={
            "name": "Backup Failed", "priority": "critical", "operator": "gte", "is_active": True})
        for name in ("Uttar Pradesh", "Bihar", "हिन्दी"):
            Region.objects.create(description=name)
        self.before = temporary_databases()
        self.addCleanup(self.drop_strays)

    def drop_strays(self):
        for name in temporary_databases() - self.before:
            restoretest.drop_database(name)

    def backup(self):
        run = services.execute(services.request_backup(self.owner, starts_at=timezone.now()).pk)
        self.assertEqual(run.status, BackupRun.SUCCESS, run.error)
        return run

    def announce(self, run):
        return restoretest.request(run, self.owner)

    def check(self, run):
        return restoretest.execute(self.announce(run).pk)

    def failed(self, run):
        with self.assertLogs("databackup.restoretest", "ERROR"):
            return self.check(run)

    def assertNothingLeft(self, test, run):
        self.assertFalse(test.database_pending)
        self.assertEqual(temporary_databases() - self.before, set())
        # only the encrypted backup: no readable copy of it was written
        self.assertEqual(os.listdir(self.folder), [run.file_name])

    def alerts(self):
        return Notification.objects.filter(rule__rule_key="system.backup_failed")

    def rewrite(self, run, data, sealed_with=PASSPHRASE):
        """Put a different file where the backup's file was, and record it as what the backup made."""
        path = os.path.join(self.folder, run.file_name)
        with open(path, "wb") as out:
            encryptor = crypto.Encryptor(out, sealed_with)
            encryptor.write(data)
            encryptor.close()
        with open(path, "rb") as handle:
            run.sha256 = hashlib.sha256(handle.read()).hexdigest()
        run.save(update_fields=["sha256"])

    def test_a_backup_saves_its_record_counts(self):
        run = self.backup()
        self.assertEqual(run.table_counts["public.broiler_region"], 3)
        self.assertEqual(run.table_counts["public.auth_user"], 1)
        self.assertEqual(run.table_counts["public.databackup_pausestate"], 0)     # its data is left out
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM information_schema.tables "
                           "WHERE table_schema = 'public' AND table_type = 'BASE TABLE'")
            self.assertEqual(len(run.table_counts), cursor.fetchone()[0])

    def test_a_good_backup_passes_and_the_temporary_database_is_removed(self):
        run = self.backup()
        Region.objects.create(description="Entered after the backup")
        made = []
        real = restoretest._examine

        def look(name, *args):
            made.append((name, database_exists(name)))
            return real(name, *args)

        with mock.patch.object(restoretest, "_examine", look):
            test = self.check(run)
        self.assertEqual((test.status, test.error, test.differences), (RestoreTest.PASSED, "", []))
        self.assertTrue(test.counts_compared)
        self.assertEqual(test.tables, len(run.table_counts))
        self.assertEqual(test.records, sum(run.table_counts.values()))
        self.assertEqual(made, [(test.database_name, True)])
        self.assertRegex(test.database_name, r"^htb_restore_test_\d+_[0-9a-f]{8}$")
        self.assertNothingLeft(test, run)
        self.assertEqual(Region.objects.count(), 4)                     # the ERP's data is as it was
        self.assertEqual(self.alerts().count(), 0)
        self.assertFalse(PauseState.objects.get(pk=1).starts_at)        # a test pauses nothing

    def test_what_is_saved_while_the_backup_runs_does_not_upset_the_counts(self):
        """GPS readings and the like keep arriving: the counts and the file are of one and the same moment."""
        real = services._dump

        def saved_meanwhile(path, watch, snapshot=None):
            self.assertTrue(snapshot)
            with other_connection() as other:                           # after the count, before the dump
                other.execute(
                    "INSERT INTO broiler_region (code, description, is_active, is_locked, created_at, updated_at)"
                    " VALUES ('ZZ-9', 'Arrived during the backup', true, false, now(), now())")
            real(path, watch, snapshot)

        with mock.patch.object(services, "_dump", saved_meanwhile):
            run = self.backup()
        self.assertEqual(Region.objects.count(), 4)
        self.assertEqual(run.table_counts["public.broiler_region"], 3)
        test = self.check(run)
        self.assertEqual((test.status, test.differences), (RestoreTest.PASSED, []), test.error)

    def test_if_the_records_cannot_be_counted_the_backup_is_still_taken(self):
        import psycopg
        with mock.patch("databackup.counts.count_tables", side_effect=psycopg.OperationalError("no")), \
                self.assertLogs("databackup.counts", "ERROR"):
            run = self.backup()
        self.assertIsNone(run.table_counts)
        test = self.check(run)
        self.assertEqual((test.status, test.counts_compared), (RestoreTest.PASSED, False), test.error)
        self.assertEqual(test.records > 0, True)
        self.assertNothingLeft(test, run)

    def test_records_that_do_not_match_fail_it_and_alert(self):
        run = self.backup()
        run.table_counts["public.broiler_region"] = 4
        run.table_counts["public.a_table_that_is_not_there"] = 1
        run.save(update_fields=["table_counts"])
        test = self.failed(run)
        self.assertEqual(test.status, RestoreTest.FAILED)
        self.assertIn("2 table(s)", test.error)
        self.assertEqual(test.differences, [
            {"table": "public.a_table_that_is_not_there", "expected": 1, "found": None},
            {"table": "public.broiler_region", "expected": 4, "found": 3}])
        self.assertNothingLeft(test, run)
        alert = self.alerts().get()
        self.assertEqual(alert.title, "Restore Test Failed")
        self.assertEqual([r.user for r in alert.recipients.all()], [self.owner])

    def test_a_changed_file_is_caught_before_any_database_is_made(self):
        run = self.backup()
        path = os.path.join(self.folder, run.file_name)
        with open(path, "r+b") as handle:
            handle.seek(os.path.getsize(path) // 2)
            byte = handle.read(1)
            handle.seek(-1, os.SEEK_CUR)
            handle.write(bytes([byte[0] ^ 1]))
        with mock.patch.object(restoretest, "create_database") as create:
            test = self.failed(run)
        create.assert_not_called()
        self.assertIn("has changed since the backup was made", test.error)
        self.assertEqual(test.database_name, "")
        self.assertNothingLeft(test, run)

    def test_a_different_passphrase_says_so(self):
        run = self.backup()
        with self.settings(BACKUP_PASSPHRASE="a different long passphrase"):
            test = self.failed(run)
        self.assertEqual(test.status, RestoreTest.FAILED)
        self.assertIn("current backup passphrase", test.error)
        self.assertNotIn("a different long passphrase", test.error)
        self.assertNothingLeft(test, run)

    def test_a_file_pg_restore_cannot_read_fails_it(self):
        run = self.backup()
        self.rewrite(run, b"this is not a database archive" * 100)
        test = self.failed(run)
        self.assertIn("pg_restore could not restore it", test.error)
        self.assertNothingLeft(test, run)

    def test_a_missing_file_fails_it(self):
        run = self.backup()
        test = self.announce(run)
        os.remove(os.path.join(self.folder, run.file_name))
        with self.assertLogs("databackup.restoretest", "ERROR"):
            test = restoretest.execute(test.pk)
        self.assertIn("no longer in storage", test.error)

    def test_cancelling_while_it_restores_removes_the_database_without_an_alert(self):
        run = self.backup()
        real = restoretest._restore

        def cancelled(source, name, watch):
            restoretest.cancel(self.owner)
            watch.check()
            real(source, name, watch)

        with mock.patch.object(restoretest, "_restore", cancelled):
            test = self.check(run)
        self.assertEqual((test.status, test.error), (RestoreTest.CANCELLED, ""))
        self.assertNothingLeft(test, run)
        self.assertEqual(self.alerts().count(), 0)

    def test_running_out_of_time_fails_it_and_removes_the_database(self):
        run = self.backup()
        real = restoretest._restore

        def out_of_time(source, name, watch):
            watch.deadline = timezone.now()
            real(source, name, watch)

        with mock.patch.object(restoretest, "_restore", out_of_time):
            test = self.failed(run)
        self.assertIn("longer than 60 minutes", test.error)
        self.assertNothingLeft(test, run)

    def test_a_database_left_by_a_dead_process_is_removed_later(self):
        run = self.backup()
        test = self.announce(run)
        name = restoretest.new_name(test.pk)
        restoretest.create_database(name)
        RestoreTest.objects.filter(pk=test.pk).update(
            status=RestoreTest.RUNNING, database_name=name, database_pending=True,
            heartbeat_at=timezone.now() - datetime.timedelta(seconds=300))
        self.assertTrue(database_exists(name))
        with self.assertLogs("databackup.restoretest", "ERROR"):
            call_command("backup_scheduler", once=True)
        test.refresh_from_db()
        self.assertEqual((test.status, test.database_pending), (RestoreTest.FAILED, False))
        self.assertIn("says nothing about the backup", test.error)
        self.assertFalse(database_exists(name))

    def test_a_database_that_cannot_be_removed_stays_listed_and_is_tried_again(self):
        run = self.backup()
        real = restoretest.drop_database
        with mock.patch.object(restoretest, "drop_database", side_effect=RuntimeError("busy")), \
                self.assertLogs("databackup.restoretest", "ERROR"):
            test = self.check(run)
        self.assertEqual((test.status, test.database_pending), (RestoreTest.PASSED, True), test.error)
        self.assertTrue(database_exists(test.database_name))
        self.assertEqual(list(restoretest.leftovers()), [])             # its process may still be at work
        RestoreTest.objects.filter(pk=test.pk).update(heartbeat_at=timezone.now() - datetime.timedelta(hours=1))
        self.assertEqual(list(restoretest.leftovers()), [test])
        self.assertIs(restoretest.drop_database, real)
        restoretest.tidy()
        test.refresh_from_db()
        self.assertFalse(test.database_pending)
        self.assertFalse(database_exists(test.database_name))

    def test_a_test_can_be_run_while_entries_are_held_paused(self):
        run = services.execute(services.request_backup(self.owner, keep_paused=True, starts_at=timezone.now()).pk)
        test = self.check(run)
        self.assertEqual(test.status, RestoreTest.PASSED, test.error)
        self.assertIsNotNone(PauseState.objects.get(pk=1).starts_at)    # still held

    def test_the_command_the_erp_starts_carries_it_out(self):
        from io import StringIO
        test = self.announce(self.backup())
        out = StringIO()
        call_command("run_restore_test", str(test.pk), stdout=out)
        self.assertIn("Passed", out.getvalue())


class OnlyItsOwnDatabaseTests(BackupSetup, TestCase):
    def test_no_other_database_is_ever_created_or_removed(self):
        names = [connection.settings_dict["NAME"], "postgres", "template0", "", None, "htb_restore_test_",
                 "htb_restore_test_1_XYZ", "htb_restore_test_1_deadbeef\n", "my_htb_restore_test_1_deadbeef",
                 'htb_restore_test_1_deadbeef"; DROP DATABASE postgres; --']
        for name in names:
            for action in (restoretest.drop_database, restoretest.create_database):
                with self.subTest(name=name, action=action.__name__), \
                        mock.patch("django.db.backends.utils.CursorWrapper.execute") as execute:
                    with self.assertRaisesMessage(RuntimeError, "Refusing to touch"):
                        action(name)
                    execute.assert_not_called()

    def test_even_a_well_formed_name_is_refused_if_it_is_the_one_in_use(self):
        with mock.patch.dict(connection.settings_dict, {"NAME": "htb_restore_test_1_deadbeef"}):
            with self.assertRaises(RuntimeError):
                restoretest._only_ours("htb_restore_test_1_deadbeef")

    def test_new_names_pass_and_differ(self):
        first, second = restoretest.new_name(7), restoretest.new_name(7)
        self.assertNotEqual(first, second)
        restoretest._only_ours(first)
        self.assertLess(len(restoretest.new_name(10 ** 12)), 64)


class RestoreButtonTests(BackupSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.superuser()
        self.client.force_login(self.owner)
        self.run = self.make_run(file_name="hitech-bims-test.dump.htbk", size=6, sha256="a" * 64)

    def press(self, run=None, **extra):
        return self.client.post(reverse("data_backup_restore_test", args=[(run or self.run).pk]), **extra)

    def test_only_a_superuser(self):
        urls = [reverse("data_backup_restore_test", args=[self.run.pk]), reverse("data_backup_restore_cancel")]
        for user in (self.user(), self.user("manager", is_staff=True)):
            self.client.force_login(user)
            for url in urls:
                self.assertEqual(self.client.post(url).status_code, 403, url)
            self.assertEqual(self.client.get(reverse("data_backup_restore_status")).status_code, 403)
        self.client.logout()
        for url in urls:
            self.assertEqual(self.client.post(url).status_code, 302, url)
        self.assertEqual(RestoreTest.objects.count(), 0)

    def test_it_only_starts_by_post(self):
        self.assertEqual(self.client.get(reverse("data_backup_restore_test", args=[self.run.pk])).status_code, 405)
        self.assertEqual(self.client.get(reverse("data_backup_restore_cancel")).status_code, 405)

    def test_pressing_it_starts_one_test_and_records_who(self):
        response = self.press(follow=True)
        self.assertContains(response, f"Restore test of backup {self.run.pk} started")
        self.assertContains(response, "Cancel test")
        test = RestoreTest.objects.get()
        self.assertEqual((test.run, test.status, test.requested_by),
                         (self.run, RestoreTest.WAITING, self.owner))
        self.assertTrue(BackupEvent.objects.filter(action="Started a restore test", user=self.owner).exists())
        self.assertContains(self.press(follow=True), "already running")
        self.assertEqual(RestoreTest.objects.count(), 1)
        data = self.client.get(reverse("data_backup_restore_status")).json()
        self.assertEqual(data, {"active": test.pk, "step": "Waiting to start"})
        self.client.post(reverse("data_backup_restore_cancel"))
        self.assertEqual(RestoreTest.objects.get().status, RestoreTest.CANCELLED)
        self.assertEqual(self.client.get(reverse("data_backup_restore_status")).json()["active"], None)

    def test_it_starts_during_a_pause_that_is_being_held(self):
        self.set_pause(starts=-30, ends=None, kept=True)
        self.press()
        self.assertEqual(RestoreTest.objects.count(), 1)
        self.client.post(reverse("data_backup_restore_cancel"))
        self.assertEqual(RestoreTest.objects.get().status, RestoreTest.CANCELLED)

    def test_not_while_a_backup_is_waiting_or_running(self):
        self.make_run(status=BackupRun.WAITING)
        self.assertContains(self.press(follow=True), "Test after it has finished")
        self.assertEqual(RestoreTest.objects.count(), 0)

    def test_not_for_a_backup_without_a_file(self):
        failed = self.make_run(status=BackupRun.FAILED)
        removed = self.make_run(file_name="x.htbk", removed_at=timezone.now())
        for run in (failed, removed):
            self.assertContains(self.press(run, follow=True), "no file to test")
        self.assertEqual(RestoreTest.objects.count(), 0)

    def test_when_the_database_user_may_not_create_databases_the_page_says_so(self):
        reason = "The ERP&#x27;s database user is not allowed to create databases"
        with mock.patch.object(restoretest, "problems", return_value=[
                "The ERP's database user is not allowed to create databases, so it cannot test."]):
            page = self.client.get(reverse("data_backup"))
            self.assertContains(page, "Restore tests cannot be run here")
            self.assertContains(page, reason)
            self.assertContains(self.press(follow=True), reason)
        self.assertEqual(RestoreTest.objects.count(), 0)

    def test_if_the_process_cannot_start_the_test_is_marked_failed(self):
        with mock.patch.object(runner, "start", side_effect=OSError("no")), self.assertLogs("databackup"):
            self.press()
        self.assertEqual(RestoreTest.objects.get().status, RestoreTest.FAILED)

    def test_the_process_started_is_the_restore_test_one(self):
        test = RestoreTest.objects.create(run=self.run)
        with self.settings(BACKUP_RUNNER="process", BASE_DIR=self.folder), \
                mock.patch("databackup.runner.subprocess.Popen") as started:
            runner.start(test, "run_restore_test")
        self.assertEqual(started.call_args.args[0][-2:], ["run_restore_test", str(test.pk)])

    def test_the_page_says_how_each_test_went(self):
        def made(status, **extra):
            return RestoreTest.objects.create(run=self.run, status=status, finished_at=timezone.now(), **extra)

        made(RestoreTest.PASSED, counts_compared=False, tables=350, records=12)
        page = self.client.get(reverse("data_backup"))
        self.assertContains(page, "(record counts not compared)")
        self.assertContains(page, "none were saved with this backup")
        made(RestoreTest.FAILED, counts_compared=True, error="1 table(s) do not hold the number of records",
             differences=[{"table": "public.broiler_region", "expected": 4, "found": None}])
        page = self.client.get(reverse("data_backup"))
        self.assertContains(page, "Restore test failed on")
        self.assertContains(page, "public.broiler_region: saved 4, restored no such table")
        made(RestoreTest.PASSED, counts_compared=True, tables=350, records=12)
        self.assertContains(self.client.get(reverse("data_backup")),
                            "All 350 tables hold the numbers of records saved")

    def test_a_dead_test_is_given_up_on_when_the_page_is_opened(self):
        test = RestoreTest.objects.create(run=self.run, status=RestoreTest.RUNNING,
                                          heartbeat_at=timezone.now() - datetime.timedelta(seconds=300))
        with self.assertLogs("databackup.restoretest", "ERROR"):
            self.client.get(reverse("data_backup"))
        test.refresh_from_db()
        self.assertEqual(test.status, RestoreTest.FAILED)

    def test_an_old_file_is_not_removed_while_it_is_being_tested(self):
        self.make_run(file_name="newest.htbk")
        BackupRun.objects.filter(pk=self.run.pk).update(
            finished_at=timezone.now() - datetime.timedelta(days=90))
        test = RestoreTest.objects.create(run=self.run, status=RestoreTest.RUNNING)
        with mock.patch("databackup.storage.get_storage") as files:
            self.assertEqual(services.prune(), 0)
            files.return_value.delete.assert_not_called()
            RestoreTest.objects.filter(pk=test.pk).update(status=RestoreTest.PASSED)
            self.assertEqual(services.prune(), 1)

    def test_the_alert_rule_from_the_migration_is_not_added_twice_by_the_setup_command(self):
        before = AlertRule.objects.filter(rule_key="system.backup_failed").count()
        call_command("seed_alert_rules", stdout=open(os.devnull, "w", encoding="utf-8"))
        self.assertEqual((before, AlertRule.objects.filter(rule_key="system.backup_failed").count()), (1, 1))
