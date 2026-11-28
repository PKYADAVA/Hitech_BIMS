"""PostgreSQL's own backup programs: finding them, and giving them the ERP's database to work on."""
import glob
import os
import re
import shutil
import subprocess

from django.conf import settings
from django.db import connection


def find(name):
    """The path of ``pg_dump`` or ``pg_restore``, or None. ``PG_BIN_DIR`` wins; then the PATH; then the
    usual install folders (newest version first)."""
    program = f"{name}.exe" if os.name == "nt" else name
    folder = getattr(settings, "PG_BIN_DIR", "")
    if folder:
        path = os.path.join(folder, program)
        return path if os.path.isfile(path) else None
    found = shutil.which(name)
    if found:
        return found
    patterns = ([rf"C:\Program Files\PostgreSQL\*\bin\{program}"] if os.name == "nt"
                else [f"/usr/lib/postgresql/*/bin/{program}"])
    matches = [p for pattern in patterns for p in glob.glob(pattern)]

    def version(path):
        numbers = re.findall(r"[\\/](\d+)[\\/]bin", path)
        return int(numbers[-1]) if numbers else 0

    return max(matches, key=version) if matches else None


def major_version(path):
    """The major version a program reports, or None if it will not run."""
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"\(PostgreSQL\)\s+(\d+)", out)
    return int(found.group(1)) if found else None


def server_major_version():
    connection.ensure_connection()
    return connection.pg_version // 10000


def environment():
    """The environment for a program that connects to the ERP's database. The password travels here, never
    on the command line, where other users of the machine could read it."""
    db = connection.settings_dict
    env = os.environ.copy()
    env.pop("BACKUP_PASSPHRASE", None)
    values = {"PGHOST": db.get("HOST"), "PGPORT": db.get("PORT"), "PGUSER": db.get("USER"),
              "PGPASSWORD": db.get("PASSWORD"), "PGDATABASE": db.get("NAME"),
              "PGSSLMODE": (db.get("OPTIONS") or {}).get("sslmode"), "PGCONNECT_TIMEOUT": "20"}
    for key, value in values.items():
        if value:
            env[key] = str(value)
    return env
