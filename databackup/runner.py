"""Starting the process that carries a backup out. A backup can outlast a web request, so it never runs inside
one."""
import os
import subprocess
import sys
import threading

from django.conf import settings

#: What the backup processes say, in a file of their own: the shared log is rotated while several processes
#: hold it, which on Windows loses lines, and a process that dies while starting reaches no log at all.
OUTPUT_LOG = ("logs", "backup-process.log")
OUTPUT_LOG_LIMIT = 1024 * 1024


def _output():
    """Where the process's output goes: the file above, started afresh once it is large."""
    path = os.path.join(str(settings.BASE_DIR), *OUTPUT_LOG)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        large = os.path.exists(path) and os.path.getsize(path) > OUTPUT_LOG_LIMIT
        return open(path, "wb" if large else "ab")
    except OSError:
        return None


def start(item, name="run_backup"):
    """Start ``manage.py <name> <item.pk>``: a backup or a restore test. ``BACKUP_RUNNER``: "process" (the
    default) does so; "none" starts nothing, for tests and for someone running the command by hand."""
    if getattr(settings, "BACKUP_RUNNER", "process") != "process":
        return
    command = [sys.executable, os.path.join(str(settings.BASE_DIR), "manage.py"), name, str(item.pk)]
    output = _output()
    sink = output if output is not None else subprocess.DEVNULL
    options = {"cwd": str(settings.BASE_DIR), "stdin": subprocess.DEVNULL, "stdout": sink, "stderr": sink}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    else:
        options["start_new_session"] = True
    try:
        process = subprocess.Popen(command, **options)
    finally:
        if output is not None:
            output.close()                           # the new process has its own handle on it
    # Collect it when it ends, so that no finished process is left lying about under the web server.
    threading.Thread(target=process.wait, daemon=True).start()
