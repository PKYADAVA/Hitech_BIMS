"""Encrypting a backup file, and opening one.

This file needs only Python and the ``cryptography`` package (no Django, no ERP), so a downloaded backup can
be opened on any computer that has it:

    python crypto.py decrypt backup.dump.htbk backup.dump

It asks for the backup passphrase. The result is an ordinary PostgreSQL custom-format archive for
``pg_restore``.

Layout: a magic line, a random salt, then records of ``flag (1 byte) | length (4 bytes) | AES-256-GCM
ciphertext``. The key comes from the passphrase and the salt (scrypt). Each record's number is its nonce, and
the flag that marks the last record is authenticated with it: a file that was changed, reordered or cut short
does not open."""
import os
import struct
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

MAGIC = b"HTBACKUP1\n"
SALT_BYTES = 16
CHUNK = 1024 * 1024
_MORE = b"\x00"
_LAST = b"\x01"


class BackupFileError(Exception):
    """The file cannot be opened: wrong passphrase, damaged, or incomplete."""


def _cipher(passphrase, salt):
    key = Scrypt(salt=salt, length=32, n=2 ** 15, r=8, p=1).derive(passphrase.encode("utf-8"))
    return AESGCM(key)


def _nonce(number):
    return number.to_bytes(12, "big")


class Encryptor:
    """Writes an encrypted file piece by piece: ``write(data)`` as it arrives, then ``close()`` once."""

    def __init__(self, out, passphrase):
        salt = os.urandom(SALT_BYTES)
        self._out = out
        self._cipher = _cipher(passphrase, salt)
        self._head = MAGIC + salt
        self._number = 0
        self._buffer = bytearray()
        out.write(self._head)

    def _record(self, flag, data):
        sealed = self._cipher.encrypt(_nonce(self._number), data, self._head + flag)
        self._out.write(flag + struct.pack(">I", len(sealed)) + sealed)
        self._number += 1

    def write(self, data):
        self._buffer.extend(data)
        while len(self._buffer) >= CHUNK:
            self._record(_MORE, bytes(self._buffer[:CHUNK]))
            del self._buffer[:CHUNK]

    def close(self):
        self._record(_LAST, bytes(self._buffer))
        self._buffer.clear()


def _read_exactly(source, count):
    data = source.read(count)
    while len(data) < count:
        more = source.read(count - len(data))
        if not more:
            raise BackupFileError("The file is incomplete.")
        data += more
    return data


def decrypt_chunks(source, passphrase):
    """The original data, piece by piece. Raises ``BackupFileError`` unless the whole file is intact."""
    if source.read(len(MAGIC)) != MAGIC:
        raise BackupFileError("This is not an ERP backup file.")
    salt = _read_exactly(source, SALT_BYTES)
    cipher = _cipher(passphrase, salt)
    head = MAGIC + salt
    number = 0
    while True:
        flag = _read_exactly(source, 1)
        length = struct.unpack(">I", _read_exactly(source, 4))[0]
        if flag not in (_MORE, _LAST) or length > CHUNK + 64:
            raise BackupFileError("The file is damaged.")
        try:
            data = cipher.decrypt(_nonce(number), _read_exactly(source, length), head + flag)
        except InvalidTag:
            raise BackupFileError("Wrong passphrase, or the file is damaged." if number == 0
                                  else "The file is damaged.") from None
        yield data
        number += 1
        if flag == _LAST:
            if source.read(1):
                raise BackupFileError("The file is damaged.")
            return


def decrypt_file(source_path, target_path, passphrase):
    """Open ``source_path`` into a new file at ``target_path``; nothing is left behind if it fails."""
    if os.path.exists(target_path):
        raise BackupFileError(f"{target_path} already exists. Choose another name.")
    part = f"{target_path}.part"
    try:
        with open(source_path, "rb") as source, open(part, "wb") as target:
            for data in decrypt_chunks(source, passphrase):
                target.write(data)
        os.replace(part, target_path)
    finally:
        if os.path.exists(part):
            os.remove(part)


def main(argv):
    if len(argv) != 3 or argv[0] != "decrypt":
        print("Usage: python crypto.py decrypt <backup.dump.htbk> <backup.dump>")
        return 2
    import getpass
    passphrase = os.environ.get("BACKUP_PASSPHRASE") or getpass.getpass("Backup passphrase: ")
    try:
        decrypt_file(argv[1], argv[2], passphrase)
    except (BackupFileError, OSError) as error:
        print(f"Could not open the backup: {error}")
        return 1
    print(f"Opened: {argv[2]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
