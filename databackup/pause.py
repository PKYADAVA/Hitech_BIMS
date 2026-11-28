"""Whether entries are paused, and the two things that make a pause hold.

* **Waiting for saves already under way.** Every request that can change data holds a shared database lock
  while it runs. A backup first announces the pause, then takes the same lock exclusively: it gets it only when
  every save that began before the announcement has finished. A save arriving later sees the announcement and
  is refused. (A database connection pooler in "transaction" mode would break this lock: connect directly, or
  use session mode.)
* **Refusing writes made by pages that are only being viewed** (a few save something while being opened).

The state is read with the database driver's own cursor, so it is no part of any page's query count, and it
needs no cache that one server process could hold and another not."""
import logging
import re
from collections import namedtuple
from contextlib import contextmanager

from django.db import connection
from django.utils import timezone
from rest_framework.exceptions import APIException

logger = logging.getLogger(__name__)

#: The database lock shared by saves and held alone by a backup.
LOCK_KEY = 0x48544255

IDLE = "idle"
WARNING = "warning"        # announced; saving still works
BACKUP = "paused"          # paused while the backup runs
HELD = "held"              # backed up, and kept paused until someone resumes

MESSAGES = {
    BACKUP: "Backup in progress. You can view records, but cannot save changes now.",
    HELD: "Entries are paused for a system update. You can view records, but cannot save changes now.",
}


class State(namedtuple("State", "run_id starts_at ends_at kept")):
    @property
    def phase(self):
        now = timezone.now()
        if self.starts_at is None or (self.ends_at is not None and now >= self.ends_at):
            return IDLE
        if now < self.starts_at:
            return WARNING
        return HELD if self.ends_at is None else BACKUP

    @property
    def paused(self):
        return self.phase in (BACKUP, HELD)

    @property
    def message(self):
        return MESSAGES.get(self.phase, MESSAGES[BACKUP])


NOT_PAUSED = State(None, None, None, False)


class EntriesPaused(APIException):
    """A change refused because entries are paused."""

    status_code = 503
    default_detail = MESSAGES[BACKUP]
    default_code = "backup_in_progress"


def _one(sql, params=()):
    """One row, read past Django's query logging and execute wrappers."""
    with connection.cursor() as cursor:
        cursor.cursor.execute(sql, params)
        return cursor.cursor.fetchone()


def current():
    """The pause as it stands. If it cannot be read (the table is not there yet, mid-deployment), nothing is
    paused: failing the other way would lock the whole ERP over a fault in the backup feature."""
    try:
        row = _one("SELECT run_id, starts_at, ends_at, kept FROM databackup_pausestate WHERE id = 1")
    except Exception:
        logger.exception("databackup: could not read the pause state")
        return NOT_PAUSED
    return State(*row) if row else NOT_PAUSED


def is_paused():
    return current().paused


@contextmanager
def writing():
    """Around a request that can change data. Yields None when it may go ahead, or the pause that refuses it."""
    held = False
    try:
        held = bool(_one("SELECT pg_try_advisory_lock_shared(%s)", [LOCK_KEY])[0])
    except Exception:
        logger.exception("databackup: could not take the save lock")
    try:
        # Read after taking the lock: a backup that announced itself before this either is seen here, or is
        # still waiting for the lock just taken.
        state = current()
        yield state if state.paused else None
    finally:
        if held:
            try:
                _one("SELECT pg_advisory_unlock_shared(%s)", [LOCK_KEY])
            except Exception:
                logger.exception("databackup: could not release the save lock")


def try_lock_out_writers():
    """True once no save is under way (and then holds the lock until ``release_writers``)."""
    return bool(_one("SELECT pg_try_advisory_lock(%s)", [LOCK_KEY])[0])


def release_writers():
    _one("SELECT pg_advisory_unlock(%s)", [LOCK_KEY])


# -- writes made while a page is only being viewed ------------------------------

#: Tables that are written while someone merely looks at the ERP, or by devices, and hold no entry of theirs:
#: sessions and sign-in tokens, the activity and access logs, GPS and sensor readings, and this feature's own.
VIEWING_TABLE_PREFIXES = (
    "django_session", "token_blacklist_", "alerts_", "user_webaccessaudit", "databackup_", "tracking_",
    "environmental_monitoring_",
)

_WRITE = re.compile(
    r'^\s*(?:insert\s+into|update|delete\s+from|truncate(?:\s+table)?)\s+(?:only\s+)?(?:"?public"?\.)?'
    r'"?([A-Za-z0-9_]+)"?', re.IGNORECASE)


def written_table(sql):
    """The table a statement writes to, or None for one that only reads."""
    found = _WRITE.match(sql) if isinstance(sql, str) else None
    return found.group(1).lower() if found else None


def refuse_writes(state):
    """A database execute wrapper for the time a page is being viewed during a pause."""
    def wrapper(execute, sql, params, many, context):
        table = written_table(sql)
        if table and not table.startswith(VIEWING_TABLE_PREFIXES):
            logger.warning("databackup: refused a write to %s while entries are paused", table)
            raise EntriesPaused(state.message)
        return execute(sql, params, many, context)
    return wrapper


def skipped(command):
    """For a scheduled job that changes records: True (and says so) while entries are paused."""
    if not is_paused():
        return False
    command.stdout.write("Skipped: entries are paused for a backup. Run it again afterwards.")
    return True
