"""Real backups: pg_dump of the test database, encrypted, then restored into a throwaway database and
compared. These need PostgreSQL's pg_dump and pg_restore and a database user allowed to create databases."""
import datetime
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import psycopg
from django.db import connection
from django.test import TransactionTestCase
from django.utils import timezone

from alerthub.models import AlertRule, Notification
from broiler.models import Region
from databackup import crypto, pause, pgtools, services
from databackup.models import BackupRun, PauseState
from databackup.tests.helpers import PASSPHRASE, BackupSetup

TOOLS = pgtools.find("pg_dump") and pgtools.find("pg_restore")


def other_connection():
    db = connection.settings_dict
    return psycopg.connect(dbname=db["NAME"], user=db["USER"], password=db["PASSWORD"],
                           host=db["HOST"] or None, port=db["PORT"] or None, autocommit=True)


@unittest.skipUnless(TOOLS, "pg_dump and pg_restore are needed")
class RealBackupTests(BackupSetup, TransactionTestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.superuser()
        # A transaction test case starts with empty tables: the rows the migrations made are made here.
        PauseState.objects.get_or_create(pk=1)
        AlertRule.objects.get_or_create(rule_key="system.backup_failed", defaults={
            "name": "Backup Failed", "priority": "critical", "operator": "gte", "is_active": True})

    def announce(self, **extra):
        return services.request_backup(self.owner, starts_at=timezone.now(), **extra)

    def path_of(self, run):
        return os.path.join(self.folder, run.file_name)

    def restore(self, run):
        """Open the file and restore it into a new database; returns a function that queries it."""
        name = f"htb_restore_check_{os.getpid()}"
        work = tempfile.mkdtemp(dir=self.folder)
        dump = os.path.join(work, "restored.dump")
        crypto.decrypt_file(self.path_of(run), dump, PASSPHRASE)
        with connection.cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')
            cursor.execute(f'CREATE DATABASE "{name}"')

        def drop():
            with connection.cursor() as cursor:
                cursor.execute(f'DROP DATABASE IF EXISTS "{name}"')

        self.addCleanup(drop)
        env = pgtools.environment()
        env["PGDATABASE"] = name
        done = subprocess.run([pgtools.find("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error",
                               "-d", name, dump], capture_output=True, text=True, env=env, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])

        def query(sql):
            db = connection.settings_dict
            with psycopg.connect(dbname=name, user=db["USER"], password=db["PASSWORD"],
                                 host=db["HOST"] or None, port=db["PORT"] or None) as restored:
                return restored.execute(sql).fetchall()

        return query

    def test_a_backup_restores_into_a_new_database_with_the_same_records_and_no_pause(self):
        for name in ("Uttar Pradesh", "Bihar", "हिन्दी"):
            Region.objects.create(description=name)
        run = services.execute(self.announce().pk)
        self.assertEqual((run.status, run.error), (BackupRun.SUCCESS, ""))
        self.assertEqual(run.size, os.path.getsize(self.path_of(run)))
        self.assertEqual(len(run.sha256), 64)
        self.assertEqual(os.listdir(self.folder), [run.file_name])           # nothing half-written left
        with open(self.path_of(run), "rb") as handle:
            self.assertTrue(handle.read().startswith(crypto.MAGIC))
        self.assertEqual(pause.current().phase, pause.IDLE)                  # entries resumed

        query = self.restore(run)
        self.assertEqual(sorted(r[0] for r in query("SELECT description FROM broiler_region")),
                         sorted(["Uttar Pradesh", "Bihar", "हिन्दी"]))
        self.assertEqual(query("SELECT username FROM auth_user"), [("owner",)])
        self.assertEqual(query("SELECT count(*) FROM databackup_pausestate"), [(0,)])
        tables = "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'"
        with connection.cursor() as cursor:
            cursor.execute(tables)
            self.assertEqual(query(tables)[0][0], cursor.fetchone()[0])

    def test_kept_paused_stays_paused_after_success_until_resumed(self):
        run = services.execute(self.announce(keep_paused=True).pk)
        self.assertEqual(run.status, BackupRun.SUCCESS, run.error)
        self.assertEqual(pause.current().phase, pause.HELD)
        self.assertIsNone(pause.current().ends_at)
        services.resume(self.owner)
        self.assertFalse(pause.is_paused())

    def test_it_waits_for_a_save_already_under_way_and_includes_it(self):
        saving = other_connection()
        self.addCleanup(saving.close)
        saving.execute("SELECT pg_advisory_lock_shared(%s)", [pause.LOCK_KEY])   # a save in progress
        finished_saving = []

        def finish_the_save():
            time.sleep(2.5)
            saving.execute(
                "INSERT INTO broiler_region (code, description, is_active, is_locked, created_at, updated_at) "
                "VALUES ('ZZ-1', 'Saved while the backup waited', true, false, now(), now())")
            finished_saving.append(timezone.now())
            saving.execute("SELECT pg_advisory_unlock_shared(%s)", [pause.LOCK_KEY])

        thread = threading.Thread(target=finish_the_save)
        run_id = self.announce().pk
        thread.start()
        run = services.execute(run_id)
        thread.join()
        self.assertEqual(run.status, BackupRun.SUCCESS, run.error)
        self.assertGreater(run.finished_at, finished_saving[0])
        query = self.restore(run)
        self.assertEqual(query("SELECT description FROM broiler_region"), [("Saved while the backup waited",)])

    def test_a_save_that_never_finishes_fails_the_backup_and_entries_resume(self):
        saving = other_connection()
        self.addCleanup(saving.close)
        saving.execute("SELECT pg_advisory_lock_shared(%s)", [pause.LOCK_KEY])
        with mock.patch.object(services, "WRITERS_SECONDS", 2), self.assertLogs("databackup.services", "ERROR"):
            run = services.execute(self.announce().pk)
        self.assertEqual(run.status, BackupRun.FAILED)
        self.assertIn("did not finish in time", run.error)
        self.assertFalse(pause.is_paused())
        self.assertEqual(os.listdir(self.folder), [])
        # and the lock was not left behind: a new save is not blocked
        with pause.writing() as refused:
            self.assertIsNone(refused)

    def test_while_the_backup_holds_the_lock_a_new_save_is_refused_and_afterwards_allowed(self):
        run_id = self.announce().pk
        seen = []
        real = services._dump

        def look_then_dump(path, watch, snapshot=None):
            other = other_connection()
            try:
                seen.append(other.execute("SELECT pg_try_advisory_lock_shared(%s)", [pause.LOCK_KEY]).fetchone()[0])
            finally:
                other.close()
            seen.append(pause.current().phase)
            real(path, watch, snapshot)

        with mock.patch.object(services, "_dump", look_then_dump):
            run = services.execute(run_id)
        self.assertEqual(run.status, BackupRun.SUCCESS, run.error)
        self.assertEqual(seen, [False, pause.BACKUP])
        other = other_connection()
        self.addCleanup(other.close)
        self.assertTrue(other.execute("SELECT pg_try_advisory_lock(%s)", [pause.LOCK_KEY]).fetchone()[0])

    def test_cancel_during_the_warning_takes_no_backup(self):
        run = services.request_backup(self.owner, starts_at=timezone.now() + datetime.timedelta(seconds=30))

        def sleep(seconds):
            services.cancel(self.owner)

        self.assertFalse(services._wait_for_start(run.pk, sleep=sleep))
        self.assertEqual(services.execute(run.pk).status, BackupRun.CANCELLED)
        self.assertEqual(os.listdir(self.folder), [])

    def test_cancel_while_it_runs_keeps_no_file(self):
        run_id = self.announce().pk
        real = services._dump

        def cancelled_midway(path, watch, snapshot=None):
            services.cancel(self.owner)
            watch.check()
            real(path, watch, snapshot)

        with mock.patch.object(services, "_dump", cancelled_midway):
            run = services.execute(run_id)
        self.assertEqual((run.status, run.file_name), (BackupRun.CANCELLED, ""))
        self.assertEqual(os.listdir(self.folder), [])
        self.assertFalse(pause.is_paused())

    def test_running_out_of_time_fails_it_stops_pg_dump_and_resumes_entries(self):
        run_id = self.announce(keep_paused=True).pk
        real = services._dump

        def out_of_time(path, watch, snapshot=None):
            watch.deadline = timezone.now()
            real(path, watch, snapshot)

        with mock.patch.object(services, "_dump", out_of_time), self.assertLogs("databackup.services", "ERROR"):
            run = services.execute(run_id)
        self.assertEqual(run.status, BackupRun.FAILED)
        self.assertIn("longer than the time allowed", run.error)
        self.assertFalse(pause.is_paused())                       # even though it was to stay paused
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_pg_dump_that_fails_is_a_failed_backup_with_an_alert_and_no_password_in_it(self):
        env = pgtools.environment()
        env["PGDATABASE"] = "no_such_database_for_this_test"
        with mock.patch.object(pgtools, "environment", return_value=env), \
                self.assertLogs("databackup.services", "ERROR"):
            run = services.execute(self.announce().pk)
        self.assertEqual(run.status, BackupRun.FAILED)
        self.assertIn("pg_dump failed", run.error)
        self.assertNotIn(PASSPHRASE, run.error)
        if connection.settings_dict["PASSWORD"]:
            self.assertNotIn(connection.settings_dict["PASSWORD"], run.error)
        self.assertEqual(os.listdir(self.folder), [])
        self.assertFalse(pause.is_paused())
        self.assertEqual(Notification.objects.filter(rule__rule_key="system.backup_failed").count(), 1)

    def test_the_passphrase_is_not_handed_to_pg_dump(self):
        with mock.patch.dict(os.environ, {"BACKUP_PASSPHRASE": PASSPHRASE}):
            self.assertNotIn("BACKUP_PASSPHRASE", pgtools.environment())

    def test_the_command_the_erp_starts_carries_it_out(self):
        from io import StringIO

        from django.core.management import call_command
        out = StringIO()
        run = self.announce()
        call_command("run_backup", str(run.pk), stdout=out)
        self.assertIn("Successful", out.getvalue())
