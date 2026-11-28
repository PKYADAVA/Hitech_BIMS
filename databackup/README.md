# Data Backup

Backs up the **whole ERP database**, and pauses entries while it does. For superusers, at **Account menu →
Data Backup** (`/data-backup/`). Uploaded photos and attachments are **not** included; back those up
separately.

## How a backup goes

1. It is announced. Every signed-in web user sees a countdown. Saving still works.
2. Entries pause. The ERP waits for saves already under way, then runs `pg_dump`.
3. The file is encrypted as it is written, read back with `pg_restore --list`, and stored.
4. Entries resume, unless **Back up and keep entries paused** was chosen.

A backup that fails, is cancelled or passes its time limit leaves no file, and entries resume. The pause has a
fixed end time while a backup runs, so a backup process that dies cannot leave the ERP paused. A failure raises
the **Backup Failed** alert to superusers, and its reason is in the backup history.

| During a pause | |
|---|---|
| Web and phone saves, edits, deletes, approvals, Django admin, password changes | Refused (HTTP 503). The web page keeps what was typed; the phone's offline queue retries |
| Viewing records and reports, signing in and out | Works |
| GPS tracking and sensor readings | Keep saving, also after the backup's cut-off |
| Alert scan, scheduled notifications, Layer summary, idempotency clean-up | Skipped until their next run |
| Deployment commands (`migrate` and the like) | Not blocked |

The phone app shows no countdown or banner of its own.

## Restore tests

**Test restore**, beside a successful backup, checks that the file really restores. Run one after the first
backup on a server, then from time to time, and before relying on a backup for an update.

1. The stored file is compared with the checksum recorded when it was made.
2. A **temporary database** (`htb_restore_test_<number>_<random>`) is created on the same PostgreSQL server.
3. The file is decrypted straight into `pg_restore`; no unencrypted file is written. The temporary database
   itself holds a readable copy of the ERP until it is removed.
4. The number of records in every table is compared with the numbers saved with the backup. They are counted
   from the same moment of the database that `pg_dump` saved, so they must match exactly.
5. The temporary database is removed, whether the test passed, failed or was cancelled. If the process dies,
   the next test or the backup scheduler removes it; the page names any that could not be removed.

Entries are not paused, and a test can run while they are held paused after **Back up and keep entries
paused**. A failure raises the **Backup Failed** alert (titled "Restore Test Failed"). A test is stopped after
60 minutes.

It needs a database user **allowed to create databases** (the page says if not), free space on the database
server about the size of the database, and it adds load while it runs. The only databases it creates or removes
have the name shown above; it cannot restore over the ERP's own.

A pass means the file restores **with the server's passphrase** and the record counts agree. It does not
compare every value, check uploaded files, or prove that your own copy of the passphrase is right. Backups made
before restore tests existed, or whose records could not be counted, are restored but their counts are not
compared; the result says so.

## Setup

Set these in the environment (`.env` on a development computer), then restart the ERP.

| Setting | Meaning |
|---|---|
| `BACKUP_PASSPHRASE` | **Required**, at least 12 characters. Encrypts every backup. Keep a copy somewhere other than the server: **without it no backup can be opened.** If you change it, older files still need the old one |
| `BACKUP_DIR` | Folder for files when Spaces is not used. Default: `<project folder>_backups`, beside the project. Never a folder the website serves |
| `PG_BIN_DIR` | Only if `pg_dump` and `pg_restore` are not found. They must be the database's major version or newer |
| `SPACES_BACKUP_LOCATION` | With `USE_SPACES=True`: the private prefix for backups. Default `backups` |

### Nightly backups

Something has to watch the clock. Run **one** of these:

- a process kept running: `python manage.py backup_scheduler`
- or, every minute from cron or Windows Task Scheduler: `python manage.py backup_scheduler --once`

The page warns when nothing has looked for five minutes. A nightly backup that could not start on time is still
started up to two hours late, with the full warning; after that the night is skipped, so that the working day
is not paused. With the alert scan running, 26 hours without a successful backup raises an alert.

## Before using it on the live site

- [ ] The **first** release of this feature cannot use it: take a `pg_dump` by hand before that update.
- [ ] The server has `pg_dump` and `pg_restore` of a suitable version. The page says if not. **Not yet checked
      on the live host.**
- [ ] Files are stored **off the app server** (`USE_SPACES=True`). On App Platform the server's disk is erased
      at each deployment, and separate components do not share it.
- [ ] `BACKUP_PASSPHRASE` is set, and a copy is kept elsewhere.
- [ ] The scheduler is running.
- [ ] The ERP connects to PostgreSQL directly, or through a pool in **session** mode. A "transaction" mode pool
      breaks the lock that makes a backup wait for saves.
- [ ] The server has enough memory for one more Django process while a backup runs.
- [ ] Only the right people have superuser accounts.
- [ ] A **Test restore** passes on the live site. If the database user may not create databases, restore a
      backup into a test database by hand instead.
- [ ] One backup has been downloaded and opened with **your own copy** of the passphrase.
- [ ] The host's own database backups, if any, stay switched on.

## Updating the live site

1. **Back up and keep entries paused**, and wait for it to succeed. If it fails, do not update.
2. Download the file. Where restore tests can be run, run **Test restore** on it and wait for it to pass.
3. Deploy. Check the ERP.
4. Press **Resume entries**. If the page cannot be used, run `python manage.py resume_entries` on the server.

## Opening and restoring a backup

On a computer with this project (or just `databackup/crypto.py`, Python and the `cryptography` package):

```
python databackup/crypto.py decrypt hitech-bims-....dump.htbk backup.dump
createdb restore_check
pg_restore --no-owner --no-privileges --exit-on-error -d restore_check backup.dump
```

Always restore into a **new, empty** database, never over the live one. In a real emergency, check the restored
copy and then point the ERP at it. Entries made after the backup are not in it. The restored database does not
start out paused. Delete `backup.dump` when you have finished: it is not encrypted.

## When something goes wrong

- The reason is on the backup's row in **Backup history**.
- What the backup process itself printed is in `logs/backup-process.log`.
- "The backup process stopped without finishing": the process died or the server restarted.
- "Saves that were already under way did not finish in time": a save ran for more than two minutes.
- A download says the password is wrong: it asks for your **ERP sign-in password**, not the backup passphrase.
- A restore test says the file "does not open with the server's current backup passphrase": the passphrase was
  changed after that backup.

## Not built yet

Restoring over the ERP's own database from the page (deliberately), backing up uploaded files, copying backups
to a laptop automatically, and a countdown in the phone app.
