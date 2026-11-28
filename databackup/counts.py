"""How many records each table holds, as of exactly the data a backup contains.

GPS readings and sign-ins keep being saved while a backup runs, so counting "at about the same time" would not
do. PostgreSQL can hold one moment of the database still and let pg_dump save from it: the counts and the file
then describe the very same data."""
import contextlib
import logging

import psycopg
from django.db import connection
from psycopg import sql

logger = logging.getLogger(__name__)

#: Its data is left out of every backup (see ``services._dump``), so it is expected back empty.
NOT_SAVED = "public.databackup_pausestate"

#: Every table pg_dump saves the rows of: not a partition (counted through its parent), not PostgreSQL's own,
#: and not one that belongs to an extension (its rows come from the extension, not from the backup).
TABLES = """
    SELECT n.nspname, c.relname
      FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
     WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition
       AND n.nspname <> 'information_schema' AND n.nspname !~ '^pg_'
       AND NOT EXISTS (SELECT 1 FROM pg_depend d
                        WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
     ORDER BY 1, 2
"""


def connect(database=None):
    """A connection of its own to the ERP's database server: to the ERP's database, or to another one there."""
    db = connection.settings_dict
    options = db.get("OPTIONS") or {}
    values = {"dbname": database or db.get("NAME"), "user": db.get("USER"), "password": db.get("PASSWORD"),
              "host": db.get("HOST"), "port": db.get("PORT"), "connect_timeout": 20}
    values.update({key: value for key, value in options.items() if key.startswith("ssl")})
    return psycopg.connect(**{key: value for key, value in values.items() if value})


def count_tables(source, between=lambda: None):
    """{"schema.table": records} through the connection ``source``. ``between`` is called before each table,
    so that a long count can be stopped."""
    found = {}
    for schema, table in source.execute(TABLES).fetchall():
        between()
        query = sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(schema, table))
        found[f"{schema}.{table}"] = source.execute(query).fetchone()[0]
    return found


class Moment:
    """One moment of the database: pg_dump given ``snapshot`` saves exactly what ``counts`` describes.
    Both are None if the moment could not be held."""

    def __init__(self, snapshot=None, counts=None):
        self.snapshot, self.counts = snapshot, counts


@contextlib.contextmanager
def held_moment(watch):
    """Hold a moment still while the backup is taken from it. A backup never fails for want of the counts:
    if they cannot be had it goes ahead without them. Being cancelled or out of time still stops it."""
    source = None
    moment = Moment()
    try:
        try:
            source = connect()
            source.isolation_level = psycopg.IsolationLevel.REPEATABLE_READ
            source.read_only = True
            # It sits idle while pg_dump works from its snapshot.
            source.execute("SET idle_in_transaction_session_timeout = 0")
            source.execute("SET lock_timeout = '60s'")
            snapshot = source.execute("SELECT pg_export_snapshot()").fetchone()[0]
            counts = count_tables(source, watch.raise_if_stopped)
            if NOT_SAVED in counts:
                counts[NOT_SAVED] = 0
            moment = Moment(snapshot, counts)
        except psycopg.Error:
            logger.exception("databackup: could not count the records; backing up without the counts")
            if source is not None:
                source.close()                       # and the locks it took go with it
        yield moment
    finally:
        if source is not None:
            source.close()
