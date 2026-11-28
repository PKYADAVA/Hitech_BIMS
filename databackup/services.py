"""Asking for a backup, carrying it out, and what happens around it."""
import datetime
import hashlib
import logging
import os
import subprocess
import tempfile
import threading
import time

from django.apps import apps
from django.conf import settings
from django.core.files import File
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from databackup import counts, crypto, pause, pgtools, runner, storage
from databackup.models import BackupEvent, BackupRun, BackupSettings, PauseState, RestoreTest

logger = logging.getLogger(__name__)

MIN_PASSPHRASE = 12
#: How often a backup says it is alive, and how long without a word before it is given up for dead.
BEAT_SECONDS = 2
STALE_SECONDS = 90
#: How long saves already under way are given to finish.
WRITERS_SECONDS = 120
#: A nightly backup the scheduler could not start on time is still started this long afterwards, no later:
#: pausing entries in the middle of the working day would be worse than a missed night.
LATE_LIMIT = datetime.timedelta(hours=2)
#: No successful backup for this long, with nightly backups on, raises an alert.
MISSED_AFTER = datetime.timedelta(hours=26)
SCHEDULER_SILENT_AFTER = datetime.timedelta(minutes=5)


class BackupRefused(Exception):
    """Something a person asked for cannot be done; the message says why."""


class Stopped(Exception):
    """The backup was cancelled, given up on, or ran out of time."""


# -- is everything in place -----------------------------------------------------

def passphrase():
    return getattr(settings, "BACKUP_PASSPHRASE", "") or ""


def problems():
    """What stops a backup from being taken at all."""
    found = []
    if len(passphrase()) < MIN_PASSPHRASE:
        found.append(
            f"Set BACKUP_PASSPHRASE (at least {MIN_PASSPHRASE} characters) in the server's environment "
            "settings, then restart the ERP. Keep a copy somewhere safe: without it no backup can be opened.")
    if connection.vendor != "postgresql":
        return found + ["Backups need a PostgreSQL database."]
    dump, restore = pgtools.find("pg_dump"), pgtools.find("pg_restore")
    if not dump or not restore:
        found.append("PostgreSQL's pg_dump and pg_restore programs were not found on the server. Install the "
                     "PostgreSQL client tools, or set PG_BIN_DIR to the folder holding them.")
    else:
        have, need = pgtools.major_version(dump), pgtools.server_major_version()
        if have is None:
            found.append("pg_dump was found but does not run.")
        elif have < need:
            found.append(f"pg_dump is version {have} but the database is version {need}. Install version "
                         f"{need} or newer of the PostgreSQL client tools.")
    folder = storage.folder_problem()
    if folder:
        found.append(folder)
    return found


def warnings(config=None):
    """What does not stop a backup, but someone should know."""
    config = config or BackupSettings.load()
    found = []
    if not getattr(settings, "USE_SPACES", False) and not settings.DEBUG:
        found.append("Backups are kept on the same server as the ERP. If that server is lost they go with it, "
                     "and on DigitalOcean App Platform its disk is erased at every deployment. Set up private "
                     "storage (Spaces) before relying on them, and download copies.")
    if config.nightly_enabled:
        seen = config.scheduler_seen_at
        if seen is None or timezone.now() - seen > SCHEDULER_SILENT_AFTER:
            last = f"last seen {timezone.localtime(seen):%d-%b-%Y %H:%M}" if seen else "it has never run"
            found.append("Nightly backups are switched on, but the backup scheduler is not running "
                         f"({last}), so none will start by itself.")
    return found


# -- the pause row ---------------------------------------------------------------

def _locked_pause():
    """The pause row, held until the transaction ends: this is what lets only one backup be asked for."""
    PauseState.objects.get_or_create(pk=1)
    return PauseState.objects.select_for_update().get(pk=1)


def _clear(row):
    row.run, row.starts_at, row.ends_at, row.kept = None, None, None, False
    row.save()


def record(action, user=None, run=None, note="", ip=None):
    BackupEvent.objects.create(action=action, user=user, run=run, note=note[:255], ip_address=ip)


def ensure_settings_rows():
    """Make every one-row settings record that does not exist yet.

    Many pages create their settings the first time anyone opens them. During a pause that first opening would
    be refused, so they are made while saving still works, as the backup is announced."""
    for model in apps.get_models():
        maker = getattr(model, "get_solo", None)
        if not callable(maker):
            continue
        try:
            with transaction.atomic():
                maker()
        except Exception:
            logger.exception("databackup: could not prepare %s", model._meta.label)


# -- asking, cancelling, resuming ------------------------------------------------

def request_backup(user=None, *, keep_paused=False, kind=BackupRun.MANUAL, starts_at=None,
                   scheduled_for=None, ip=None):
    """Announce a backup and start the process that will carry it out."""
    found = problems()
    if found:
        raise BackupRefused(found[0])
    reap()
    ensure_settings_rows()
    config = BackupSettings.load()
    with transaction.atomic():
        row = _locked_pause()
        if BackupRun.objects.filter(status__in=BackupRun.UNFINISHED).exists():
            raise BackupRefused("A backup is already waiting or running.")
        if pause.State(row.run_id, row.starts_at, row.ends_at, row.kept).phase == pause.HELD:
            raise BackupRefused("Entries are still paused after the last backup. Resume entries first.")
        starts = starts_at or timezone.now() + datetime.timedelta(minutes=config.warning_minutes)
        run = BackupRun.objects.create(kind=kind, keep_paused=keep_paused, requested_by=user,
                                       starts_at=starts, scheduled_for=scheduled_for)
        row.run, row.starts_at, row.kept = run, starts, keep_paused
        row.ends_at = starts + datetime.timedelta(minutes=config.max_minutes)
        row.save()
        record("Started a backup" if kind == BackupRun.MANUAL else "Nightly backup announced", user, run,
               "Entries stay paused afterwards" if keep_paused else "", ip)
    try:
        runner.start(run)
    except Exception:
        logger.exception("databackup: could not start the backup process")
        fail(run.pk, "The server could not start the backup process.")
        raise BackupRefused("The server could not start the backup process.")
    return run


def cancel(user=None, ip=None):
    """Stop a backup that is waiting or running, and let entries resume. True if there was one."""
    with transaction.atomic():
        row = _locked_pause()
        run = BackupRun.objects.select_for_update().filter(status__in=BackupRun.UNFINISHED).first()
        if run is None:
            return False
        run.status, run.finished_at = BackupRun.CANCELLED, timezone.now()
        run.save(update_fields=["status", "finished_at"])
        if row.run_id == run.pk:
            _clear(row)
        record("Cancelled the backup", user, run, ip=ip)
    return True


def resume(user=None, ip=None, note=""):
    """Let entries resume, whatever paused them. True if there was anything to resume."""
    if cancel(user, ip):
        return True
    with transaction.atomic():
        row = _locked_pause()
        if row.starts_at is None:
            return False
        run = BackupRun.objects.filter(pk=row.run_id).first()
        _clear(row)
        record("Resumed entries", user, run, note, ip)
    return True


def fail(run_id, reason):
    """Record that a backup did not succeed, let entries resume, and raise the alert."""
    with transaction.atomic():
        row = _locked_pause()
        run = BackupRun.objects.select_for_update().filter(pk=run_id, status__in=BackupRun.UNFINISHED).first()
        if run is None:
            return None
        run.status, run.finished_at, run.error = BackupRun.FAILED, timezone.now(), reason[:2000]
        run.save(update_fields=["status", "finished_at", "error"])
        if row.run_id == run.pk:
            _clear(row)
    logger.error("databackup: backup %s failed: %s", run_id, reason)
    alert_failure(run)
    return run


def alert_failure(run):
    """Tell the superusers that a backup did not succeed."""
    kind = "Nightly" if run.kind == BackupRun.NIGHTLY else "Manual"
    alert_superusers("Backup Failed", f"{kind} backup {run.pk} failed: {run.error[:300]}",
                     f"backup_failed:{run.pk}", "databackup.BackupRun", run.pk, f"Backup {run.pk}")


def alert_superusers(title, message, key, label, object_id, shown_as):
    """Tell the superusers, through every active "Backup Failed" alert rule."""
    try:
        from alerthub.engine import raise_alert
        from alerthub.models import AlertRule
        for rule in AlertRule.objects.filter(rule_key="system.backup_failed", is_active=True):
            raise_alert(
                rule, title=title, message=message, dedupe_key=f"{rule.pk}:{key}", object_label=label,
                object_id=object_id, object_display=shown_as, action_url="/data-backup/",
                user_filter=lambda user: user.is_superuser)
    except Exception:
        logger.exception("databackup: could not raise the failure alert")


def reap():
    """Give up on a backup whose process has died, and tidy a pause that has run out. Safe to call often."""
    now = timezone.now()
    config = BackupSettings.load()
    longest = datetime.timedelta(minutes=config.max_minutes, seconds=60)
    for run in BackupRun.objects.filter(status__in=BackupRun.UNFINISHED):
        if now - run.heartbeat_at > datetime.timedelta(seconds=STALE_SECONDS):
            fail(run.pk, "The backup process stopped without finishing (the server may have restarted).")
        elif now > run.starts_at + longest:
            fail(run.pk, "The backup took longer than the time allowed.")
    if PauseState.objects.filter(pk=1, ends_at__lte=now).exists():
        with transaction.atomic():
            row = _locked_pause()
            if row.ends_at and row.ends_at <= timezone.now() and not BackupRun.objects.filter(
                    pk=row.run_id, status__in=BackupRun.UNFINISHED).exists():
                _clear(row)


# -- carrying it out ---------------------------------------------------------------

class Watch(threading.Thread):
    """Beside a backup or a restore test: says it is alive, and stops PostgreSQL's program if the work is
    cancelled or runs out of time (the program can wait a long while without producing or taking anything,
    so the loop that feeds or reads it cannot do this)."""

    def __init__(self, run_id, deadline, model=BackupRun):
        super().__init__(daemon=True)
        self.run_id, self.deadline, self.model = run_id, deadline, model
        self.process = None
        self.reason = None
        self._done = threading.Event()

    def run(self):
        try:
            while not self._done.is_set():
                self.check()
                self._done.wait(BEAT_SECONDS)
        finally:
            connection.close()                       # this thread's own connection

    def check(self):
        try:
            alive = self.model.objects.filter(pk=self.run_id, status=self.model.RUNNING).update(
                heartbeat_at=timezone.now())
        except Exception:
            logger.exception("databackup: heartbeat failed")
            alive = 1
        if not alive:
            self.reason = self.reason or "cancelled"
        elif timezone.now() >= self.deadline:
            self.reason = self.reason or "time"
        if self.reason and self.process and self.process.poll() is None:
            self.process.kill()

    def stop(self):
        self._done.set()
        self.join(timeout=10)

    def raise_if_stopped(self):
        if self.reason is None and timezone.now() >= self.deadline:
            self.reason = "time"
        if self.reason:
            raise Stopped(self.reason)


def _wait_for_start(run_id, sleep=time.sleep):
    """Wait out the warning. False if the backup was cancelled meanwhile."""
    while True:
        run = BackupRun.objects.filter(pk=run_id, status=BackupRun.WAITING).first()
        if run is None:
            return False
        BackupRun.objects.filter(pk=run_id).update(heartbeat_at=timezone.now())
        left = (run.starts_at - timezone.now()).total_seconds()
        if left <= 0:
            return True
        sleep(min(left, BEAT_SECONDS))


def _wait_for_writers(watch):
    limit = min(timezone.now() + datetime.timedelta(seconds=WRITERS_SECONDS), watch.deadline)
    while not pause.try_lock_out_writers():
        watch.raise_if_stopped()
        if timezone.now() >= limit:
            raise RuntimeError("Saves that were already under way did not finish in time.")
        time.sleep(0.5)


def _dump(path, watch, snapshot=None):
    """pg_dump straight into an encrypted file: no readable copy is ever written to disk. ``snapshot`` is the
    moment of the database to save (see ``counts.held_moment``)."""
    command = [pgtools.find("pg_dump"), "--format=custom", "--no-password", "--lock-wait-timeout=60000",
               f"--exclude-table-data={counts.NOT_SAVED}"]
    if snapshot:
        command.append(f"--snapshot={snapshot}")
    with tempfile.TemporaryFile() as errors, open(path, "wb") as out:
        encryptor = crypto.Encryptor(out, passphrase())
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors, stdin=subprocess.DEVNULL,
                                   env=pgtools.environment())
        watch.process = process
        try:
            while True:
                data = process.stdout.read(crypto.CHUNK)
                if not data:
                    break
                encryptor.write(data)
                watch.raise_if_stopped()
            code = process.wait()
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            process.stdout.close()
        watch.raise_if_stopped()
        if code != 0:
            errors.seek(0)
            detail = errors.read().decode("utf-8", "replace").strip()[-500:]
            raise RuntimeError(f"pg_dump failed: {detail or f'exit code {code}'}")
        encryptor.close()


def _verify(path, watch):
    """Open the whole file again and have pg_restore read its contents list."""
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen([pgtools.find("pg_restore"), "--list"], stdin=subprocess.PIPE,
                                   stdout=subprocess.DEVNULL, stderr=errors)
        listening = True
        try:
            with open(path, "rb") as source:
                for data in crypto.decrypt_chunks(source, passphrase()):
                    watch.raise_if_stopped()
                    if listening:
                        try:
                            process.stdin.write(data)
                        except OSError:              # it has read all it needs and gone
                            listening = False
            try:
                process.stdin.close()
            except OSError:
                pass
            code = process.wait(timeout=120)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if code != 0:
            errors.seek(0)
            raise RuntimeError("The finished file could not be read back: "
                               + errors.read().decode("utf-8", "replace").strip()[-500:])


def _sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as source:
        for data in iter(lambda: source.read(crypto.CHUNK), b""):
            digest.update(data)
    return digest.hexdigest()


def execute(run_id):
    """Carry out an announced backup. Run by ``manage.py run_backup``, never inside a web request."""
    if not _wait_for_start(run_id):
        return BackupRun.objects.filter(pk=run_id).first()
    now = timezone.now()
    if not BackupRun.objects.filter(pk=run_id, status=BackupRun.WAITING).update(
            status=BackupRun.RUNNING, started_at=now, heartbeat_at=now):
        return BackupRun.objects.filter(pk=run_id).first()
    run = BackupRun.objects.get(pk=run_id)
    row = PauseState.objects.filter(pk=1, run_id=run_id).first()
    if row is None or row.ends_at is None or row.ends_at <= now:
        fail(run_id, "The time allowed for this backup had already passed.")
        return BackupRun.objects.get(pk=run_id)

    watch = Watch(run_id, row.ends_at)
    name = f"hitech-bims-{timezone.localtime(now):%Y%m%d-%H%M%S}-{run_id}.dump.htbk"
    partial, stored, locked = None, None, False
    try:
        found = problems()
        if found:
            raise RuntimeError(found[0])
        watch.start()
        _wait_for_writers(watch)
        locked = True
        folder = None if getattr(settings, "USE_SPACES", False) else settings.BACKUP_DIR
        handle, partial = tempfile.mkstemp(prefix=f".partial-{run_id}-", dir=folder)
        os.close(handle)
        with counts.held_moment(watch) as moment:
            _dump(partial, watch, moment.snapshot)
        _verify(partial, watch)
        size, digest = os.path.getsize(partial), _sha256(partial)
        with open(partial, "rb") as source:
            stored = storage.get_storage().save(name, File(source))
        watch.raise_if_stopped()
        if _succeed(run_id, stored, size, digest, watch.deadline, moment.counts):
            stored = None                            # it is the backup now; keep it
    except Stopped as stop:
        if str(stop) == "time":
            fail(run_id, "The backup took longer than the time allowed.")
    except Exception as error:
        logger.exception("databackup: backup %s failed", run_id)
        fail(run_id, str(error) or error.__class__.__name__)
    finally:
        watch.process = None
        if watch.is_alive():
            watch.stop()
        if locked:
            try:
                pause.release_writers()
            except Exception:
                logger.exception("databackup: could not release the save lock")
        if partial and os.path.exists(partial):
            os.remove(partial)
        if stored:                                   # saved, but the backup did not succeed
            try:
                storage.get_storage().delete(stored)
            except Exception:
                logger.exception("databackup: could not remove %s", stored)
    return BackupRun.objects.get(pk=run_id)


def _succeed(run_id, file_name, size, digest, deadline, table_counts=None):
    with transaction.atomic():
        row = _locked_pause()
        run = BackupRun.objects.select_for_update().filter(pk=run_id, status=BackupRun.RUNNING).first()
        if run is None or timezone.now() >= deadline:
            late = run is not None
        else:
            run.status, run.finished_at = BackupRun.SUCCESS, timezone.now()
            run.file_name, run.size, run.sha256 = file_name, size, digest
            run.table_counts = table_counts
            run.save(update_fields=["status", "finished_at", "file_name", "size", "sha256", "table_counts"])
            if row.run_id == run.pk:
                if run.keep_paused:
                    row.ends_at = None               # until someone resumes entries
                    row.save(update_fields=["ends_at"])
                else:
                    _clear(row)
            return True
    if late:
        fail(run_id, "The backup took longer than the time allowed.")
    return False


# -- nightly, and clearing out old files ----------------------------------------

def nightly_time_on(day, config):
    return timezone.make_aware(datetime.datetime.combine(day, config.nightly_time))


def next_nightly(config=None, now=None):
    config = config or BackupSettings.load()
    if not config.nightly_enabled:
        return None
    now = now or timezone.now()
    today = timezone.localtime(now).date()
    for day in (today, today + datetime.timedelta(days=1)):
        at = nightly_time_on(day, config)
        if at > now and not BackupRun.objects.filter(scheduled_for=day).exists():
            return at
    return nightly_time_on(today + datetime.timedelta(days=2), config)


def tick(now=None):
    """One look by the scheduler. Returns the nightly backup it announced, or None."""
    now = now or timezone.now()
    config = BackupSettings.load()
    BackupSettings.objects.filter(pk=config.pk).update(scheduler_seen_at=now)
    reap()
    prune(now)
    if not config.nightly_enabled:
        return None
    warning = datetime.timedelta(minutes=config.warning_minutes)
    today = timezone.localtime(now).date()
    for day in (today - datetime.timedelta(days=1), today, today + datetime.timedelta(days=1)):
        at = nightly_time_on(day, config)
        if not at - warning <= now <= at + LATE_LIMIT or at < config.nightly_since:
            continue
        if BackupRun.objects.filter(scheduled_for=day).exists():
            continue
        # On time, entries pause at the set time. Late, everyone still gets the full warning.
        on_time = now <= at - warning + datetime.timedelta(minutes=2)
        starts = at if on_time else now + warning
        try:
            return request_backup(kind=BackupRun.NIGHTLY, starts_at=starts, scheduled_for=day)
        except BackupRefused as refused:
            if not problems():
                return None                          # busy: try again at the next look
            try:
                run = BackupRun.objects.create(
                    kind=BackupRun.NIGHTLY, status=BackupRun.FAILED, scheduled_for=day, starts_at=at,
                    finished_at=now, error=str(refused))
            except IntegrityError:
                return None
            alert_failure(run)
            return run
        except IntegrityError:
            return None
    return None


def prune(now=None):
    """Remove files older than the retention period. The newest successful backup is always kept."""
    now = now or timezone.now()
    config = BackupSettings.load()
    good = BackupRun.objects.filter(status=BackupRun.SUCCESS, removed_at__isnull=True)
    newest = good.order_by("-finished_at").values_list("pk", flat=True).first()
    old = (good.filter(finished_at__lt=now - datetime.timedelta(days=config.retention_days)).exclude(pk=newest)
           .exclude(restore_tests__status__in=RestoreTest.UNFINISHED))
    removed = 0
    for run in old:
        try:
            storage.get_storage().delete(run.file_name)
        except Exception:
            logger.exception("databackup: could not remove %s", run.file_name)
            continue
        run.removed_at = now
        run.save(update_fields=["removed_at"])
        removed += 1
    _remove_leftovers()
    return removed


def _remove_leftovers():
    """Half-written files a killed process left in the backup folder."""
    folder = getattr(settings, "BACKUP_DIR", "")
    if getattr(settings, "USE_SPACES", False) or not os.path.isdir(folder):
        return
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            ours = name.startswith((".partial-", storage.PROBE_PREFIX))
            if ours and time.time() - os.path.getmtime(path) > 86400:
                os.remove(path)
        except OSError:
            pass


def missed_nightly(now=None):
    """When nightly backups are on and none has succeeded for too long: since when. Otherwise None."""
    now = now or timezone.now()
    config = BackupSettings.load()
    if not config.nightly_enabled:
        return None
    last = (BackupRun.objects.filter(status=BackupRun.SUCCESS).order_by("-finished_at")
            .values_list("finished_at", flat=True).first())
    since = max(filter(None, [last, config.nightly_since]))
    return since if now - since > MISSED_AFTER else None
