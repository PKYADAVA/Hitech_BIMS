"""Where backup files are kept: a private place of their own.

Not the ``default`` storage and not ``private_media``: without Spaces both of those are the public media
folder. With Spaces, backups get their own private prefix and never a public link (the project's Spaces
settings make uploads public unless told otherwise)."""
import logging
import os
import secrets

from django.conf import settings
from django.core.files.storage import FileSystemStorage

logger = logging.getLogger(__name__)

#: The start of the name of the file that proves the backup folder can be written to.
PROBE_PREFIX = ".write-test-"


def get_storage():
    if getattr(settings, "USE_SPACES", False):
        from storages.backends.s3 import S3Storage
        return S3Storage(location=getattr(settings, "SPACES_BACKUP_LOCATION", "backups"),
                         default_acl="private", querystring_auth=True, querystring_expire=300,
                         custom_domain=None, file_overwrite=False, object_parameters={})
    return FileSystemStorage(location=settings.BACKUP_DIR, base_url=None)


def _inside(path, folder):
    path, folder = os.path.abspath(path), os.path.abspath(folder)
    return os.path.normcase(path + os.sep).startswith(os.path.normcase(folder + os.sep))


def folder_problem():
    """Why the local backup folder cannot be used, or None."""
    if getattr(settings, "USE_SPACES", False):
        return None
    folder = settings.BACKUP_DIR
    public = [settings.MEDIA_ROOT, settings.STATIC_ROOT, *getattr(settings, "STATICFILES_DIRS", [])]
    if any(root and _inside(folder, root) for root in public):
        return "The backup folder is inside a folder the website serves. Set BACKUP_DIR to somewhere else."
    # A name of its own every time: the page, the backup process and the scheduler may all be checking at this
    # very moment. With one shared name they removed each other's file, and a backup failed for nothing.
    probe = os.path.join(folder, f"{PROBE_PREFIX}{os.getpid()}-{secrets.token_hex(6)}")
    try:
        os.makedirs(folder, exist_ok=True)
        with open(probe, "xb"):
            pass
    except OSError:
        return "The ERP cannot write to the backup folder. Set BACKUP_DIR to a folder it can write to."
    try:
        os.remove(probe)
    except OSError:                              # it could be written, which is what was asked
        logger.warning("databackup: could not remove %s yet", probe)
    return None


def where():
    """A sentence for the page: where the files are."""
    if getattr(settings, "USE_SPACES", False):
        return "DigitalOcean Spaces (private)"
    return f"This server's disk: {settings.BACKUP_DIR}"
