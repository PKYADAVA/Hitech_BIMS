"""Checking that a backup really restores.

The file is restored into a temporary database made for the check, on the same PostgreSQL server, compared with
the record counts saved with the backup, and the temporary database is removed. The ERP's own database is only
read from. Nothing here can restore over it, and the only databases removed are ones a check itself made."""
import datetime
import hashlib
import logging
import re
import secrets
import subprocess
import tempfile

from django.db import connection, transaction
from django.utils import timezone

from databackup import counts, crypto, pgtools, runner, services, storage
from databackup.models import BackupRun, RestoreTest

logger = logging.getLogger(__name__)

PREFIX = "htb_restore_test_"
#: The only shape of name that is ever created or removed.
NAME = re.compile(r"htb_restore_test_\d+_[0-9a-f]{8}")
LIMIT_MINUTES = 60
DIFFERENCES_KEPT = 20


class _Unusable(Exception):
    """The backup cannot be restored as it is; the message says why."""


def problems():
    """What stops a restore test from being run."""
    found = services.problems()
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT rolcreatedb OR rolsuper FROM pg_roles WHERE rolname = current_user")
            row = cursor.fetchone()
        if not (row and row[0]):
            found.append("The ERP's database user is not allowed to create databases, so it cannot make the "
                         "temporary one a restore test needs. Backups themselves are not affected.")
    return found


def database_size():
    """Roughly the room a test needs on the database server, in bytes."""
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_database_size(current_database())")
        return cursor.fetchone()[0]


# -- asking, cancelling, giving up ------------------------------------------------

def request(run, user=None, ip=None):
    """Announce a restore test of ``run`` and start the process that will carry it out."""
    tidy()
    found = problems()
    if found:
        raise services.BackupRefused(found[0])
    if not run.downloadable:
        raise services.BackupRefused("That backup has no file to test.")
    with transaction.atomic():
        services._locked_pause()                     # only one of these decisions is made at a time
        if BackupRun.objects.filter(status__in=BackupRun.UNFINISHED).exists():
            raise services.BackupRefused("A backup is waiting or running. Test after it has finished.")
        if RestoreTest.objects.filter(status__in=RestoreTest.UNFINISHED).exists():
            raise services.BackupRefused("A restore test is already running.")
        test = RestoreTest.objects.create(run=run, requested_by=user)
        services.record("Started a restore test", user, run, ip=ip)
    try:
        runner.start(test, "run_restore_test")
    except Exception:
        logger.exception("databackup: could not start the restore test process")
        fail(test.pk, "The server could not start the restore test process.")
        raise services.BackupRefused("The server could not start the restore test process.")
    return test


def cancel(user=None, ip=None):
    """Stop the restore test that is waiting or running. True if there was one."""
    with transaction.atomic():
        test = RestoreTest.objects.select_for_update().filter(status__in=RestoreTest.UNFINISHED).first()
        if test is None:
            return False
        test.status, test.finished_at, test.step = RestoreTest.CANCELLED, timezone.now(), ""
        test.save(update_fields=["status", "finished_at", "step"])
        services.record("Cancelled the restore test", user, test.run, ip=ip)
    return True


def fail(test_id, reason, differences=None, **result):
    """Record that a test did not pass, and tell the superusers: a backup that cannot be restored is no
    backup."""
    changed = RestoreTest.objects.filter(pk=test_id, status__in=RestoreTest.UNFINISHED).update(
        status=RestoreTest.FAILED, finished_at=timezone.now(), step="", error=reason[:2000],
        differences=differences or [], **result)
    if not changed:
        return None
    test = RestoreTest.objects.get(pk=test_id)
    logger.error("databackup: restore test %s of backup %s failed: %s", test.pk, test.run_id, reason)
    services.alert_superusers(
        "Restore Test Failed", f"Restore test of backup {test.run_id} failed: {reason[:300]}",
        f"restore_test_failed:{test.pk}", "databackup.RestoreTest", test.pk, f"Restore test {test.pk}")
    return test


def reap():
    """Give up on a test whose process has died or that has run far too long. Safe to call often."""
    now = timezone.now()
    longest = datetime.timedelta(minutes=LIMIT_MINUTES, seconds=60)
    for test in RestoreTest.objects.filter(status__in=RestoreTest.UNFINISHED):
        if now - test.heartbeat_at > datetime.timedelta(seconds=services.STALE_SECONDS):
            fail(test.pk, "The restore test process stopped without finishing (the server may have restarted). "
                          "This says nothing about the backup; run the test again.")
        elif now - test.created_at > longest:
            fail(test.pk, f"The test took longer than {LIMIT_MINUTES} minutes.")


def leftovers():
    """Finished tests whose temporary database may still exist, once their process has had time to remove it."""
    quiet = timezone.now() - datetime.timedelta(seconds=services.STALE_SECONDS)
    return (RestoreTest.objects.filter(database_pending=True, heartbeat_at__lt=quiet)
            .exclude(status__in=RestoreTest.UNFINISHED))


def tidy():
    """Give up on dead tests and remove any temporary database one of them left behind."""
    reap()
    for test in leftovers():
        _remove(test.pk, test.database_name)


# -- the temporary database ---------------------------------------------------------

def new_name(test_id):
    return f"{PREFIX}{test_id}_{secrets.token_hex(4)}"


def _only_ours(name):
    """The last line of defence: nothing but a restore test's own database is ever created or removed."""
    if not NAME.fullmatch(name or "") or name == connection.settings_dict["NAME"]:
        raise RuntimeError(f"Refusing to touch the database {name!r}: it is not a restore test's own.")
    return connection.ops.quote_name(name)


def create_database(name):
    quoted = _only_ours(name)
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_encoding_to_char(encoding) FROM pg_database WHERE datname = current_database()")
        encoding = cursor.fetchone()[0]
        cursor.execute(f"CREATE DATABASE {quoted} TEMPLATE template0 ENCODING '{encoding}'")
        # It will hold a full copy of the ERP: nobody else on the server needs to connect to it.
        cursor.execute(f"REVOKE CONNECT ON DATABASE {quoted} FROM PUBLIC")


def drop_database(name):
    quoted = _only_ours(name)
    force = " WITH (FORCE)" if pgtools.server_major_version() >= 13 else ""
    with connection.cursor() as cursor:
        cursor.execute(f"DROP DATABASE IF EXISTS {quoted}{force}")


def _remove(test_id, name):
    """Remove a test's database. If it cannot be removed the test stays marked, to be tried again."""
    try:
        drop_database(name)
    except Exception:
        logger.exception("databackup: could not remove the temporary database %s", name)
        return False
    RestoreTest.objects.filter(pk=test_id).update(database_pending=False)
    return True


# -- carrying it out -------------------------------------------------------------------

def _step(test_id, words):
    RestoreTest.objects.filter(pk=test_id).update(step=words)


def _check_unchanged(source, run, watch):
    digest = hashlib.sha256()
    for data in iter(lambda: source.read(crypto.CHUNK), b""):
        watch.raise_if_stopped()
        digest.update(data)
    if digest.hexdigest() != run.sha256:
        raise _Unusable("The stored file has changed since the backup was made. Do not rely on this backup.")


def _restore(source, name, watch):
    """The file, opened and fed straight to pg_restore: no readable copy of it is written to disk."""
    command = [pgtools.find("pg_restore"), "--no-owner", "--no-privileges", "--exit-on-error",
               "--no-password", f"--dbname={name}"]
    env = pgtools.environment()
    env["PGDATABASE"] = name
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors,
                                   env=env)
        watch.process = process
        try:
            try:
                for data in crypto.decrypt_chunks(source, services.passphrase()):
                    watch.raise_if_stopped()
                    try:
                        process.stdin.write(data)
                    except OSError:                  # it has stopped reading; its exit code says why
                        break
            except crypto.BackupFileError as error:
                raise _Unusable(
                    "The file is as the backup left it, but it does not open with the server's current backup "
                    f"passphrase. If the passphrase has been changed since, it needs the old one. ({error})")
            try:
                process.stdin.close()
            except OSError:
                pass
            code = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            watch.process = None
        watch.raise_if_stopped()                     # killed on purpose is not a fault in the backup
        if code != 0:
            errors.seek(0)
            detail = errors.read().decode("utf-8", "replace").strip()[-700:]
            raise _Unusable(f"pg_restore could not restore it: {detail or f'exit code {code}'}")


def compare(expected, found):
    """The tables whose records differ between what was saved with the backup and what was restored."""
    return [{"table": table, "expected": expected.get(table), "found": found.get(table)}
            for table in sorted(set(expected) | set(found)) if expected.get(table) != found.get(table)]


def _examine(name, run, watch):
    """What the restored database holds, and what is wrong with it. Returns (result fields, differences,
    reason it fails or "")."""
    with counts.connect(name) as restored:
        found = counts.count_tables(restored, watch.raise_if_stopped)
    result = {"tables": len(found), "records": sum(found.values()),
              "counts_compared": run.table_counts is not None}
    if not found.get("public.django_migrations") or "public.auth_user" not in found:
        return result, [], "It restored, but the ERP's basic tables are missing or empty."
    if run.table_counts is None:
        return result, [], ""
    differences = compare(run.table_counts, found)
    if differences:
        return result, differences[:DIFFERENCES_KEPT], (
            f"{len(differences)} table(s) do not hold the number of records saved with the backup.")
    return result, [], ""


def execute(test_id):
    """Carry out an announced restore test. Run by ``manage.py run_restore_test``, never inside a web
    request."""
    now = timezone.now()
    if not RestoreTest.objects.filter(pk=test_id, status=RestoreTest.WAITING).update(
            status=RestoreTest.RUNNING, started_at=now, heartbeat_at=now):
        return RestoreTest.objects.filter(pk=test_id).first()
    run = RestoreTest.objects.select_related("run").get(pk=test_id).run
    watch = services.Watch(test_id, now + datetime.timedelta(minutes=LIMIT_MINUTES), model=RestoreTest)
    try:
        found = problems()
        if found:
            raise RuntimeError(found[0])
        watch.start()
        _step(test_id, "Checking the file")
        files = storage.get_storage()
        if not run.file_name or not files.exists(run.file_name):
            raise _Unusable("The backup file is no longer in storage.")
        name = new_name(test_id)
        with files.open(run.file_name, "rb") as source:
            _check_unchanged(source, run, watch)
            source.seek(0)
            # Written down before it exists, so that it can be found and removed whatever happens next.
            RestoreTest.objects.filter(pk=test_id).update(database_name=name, database_pending=True)
            try:
                _step(test_id, "Creating a temporary database")
                create_database(name)
                _step(test_id, "Restoring")
                _restore(source, name, watch)
                _step(test_id, "Comparing records")
                result, differences, reason = _examine(name, run, watch)
            finally:
                _step(test_id, "Removing the temporary database")
                _remove(test_id, name)
        if reason:
            fail(test_id, reason, differences, **result)
        else:
            RestoreTest.objects.filter(pk=test_id, status=RestoreTest.RUNNING).update(
                status=RestoreTest.PASSED, finished_at=timezone.now(), step="", **result)
    except services.Stopped as stop:
        if str(stop) == "time":
            fail(test_id, f"The test took longer than {LIMIT_MINUTES} minutes.")
    except _Unusable as error:
        fail(test_id, str(error))
    except Exception as error:
        logger.exception("databackup: restore test %s could not be carried out", test_id)
        fail(test_id, f"The test could not be carried out: {str(error) or error.__class__.__name__}")
    finally:
        watch.process = None
        if watch.is_alive():
            watch.stop()
    return RestoreTest.objects.get(pk=test_id)
