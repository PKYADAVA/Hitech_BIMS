import io
import os
import subprocess
import sys
import tempfile
from unittest import mock

from django.test import SimpleTestCase

from databackup import crypto

PASS = "correct horse battery"


def sealed(data, passphrase=PASS, pieces=1):
    out = io.BytesIO()
    encryptor = crypto.Encryptor(out, passphrase)
    step = max(1, len(data) // pieces)
    for i in range(0, len(data), step):
        encryptor.write(data[i:i + step])
    encryptor.close()
    return out.getvalue()


def opened(blob, passphrase=PASS):
    return b"".join(crypto.decrypt_chunks(io.BytesIO(blob), passphrase))


@mock.patch.object(crypto, "CHUNK", 64)
class CryptoTests(SimpleTestCase):
    def test_what_goes_in_comes_out_whatever_its_size(self):
        for size in (0, 1, 63, 64, 65, 1000):
            with self.subTest(size=size):
                data = os.urandom(size)
                self.assertEqual(opened(sealed(data, pieces=7)), data)

    def test_the_file_does_not_show_what_is_in_it(self):
        self.assertNotIn(b"secret customer", sealed(b"secret customer " * 20))

    def test_the_wrong_passphrase_opens_nothing(self):
        with self.assertRaisesMessage(crypto.BackupFileError, "Wrong passphrase"):
            opened(sealed(b"data" * 50), "another passphrase")

    def test_a_changed_cut_short_or_added_to_file_is_refused(self):
        blob = sealed(os.urandom(500))
        record = 1 + 4 + 64 + 16                      # flag, length, data, tag
        start = len(crypto.MAGIC) + crypto.SALT_BYTES
        flipped = bytearray(blob)
        flipped[-5] ^= 1
        swapped = (blob[:start] + blob[start + record:start + 2 * record] + blob[start:start + record]
                   + blob[start + 2 * record:])
        cut_at_a_record = blob[:start + 3 * record]
        for name, bad in {"a changed byte": bytes(flipped), "records swapped": swapped,
                          "cut mid-record": blob[:-3], "cut between records": cut_at_a_record,
                          "added to": blob + b"x", "not a backup": b"hello there, not a backup"}.items():
            with self.subTest(name):
                with self.assertRaises(crypto.BackupFileError):
                    opened(bad)

    def test_a_cut_short_file_marked_as_ended_is_refused(self):
        blob = bytearray(sealed(os.urandom(500)))
        start = len(crypto.MAGIC) + crypto.SALT_BYTES
        first = blob[:start + 1 + 4 + 64 + 16]
        first[start] = 1                              # claim the first record is the last
        with self.assertRaises(crypto.BackupFileError):
            opened(bytes(first))

    def test_opening_to_a_file_leaves_nothing_behind_when_it_fails_and_overwrites_nothing(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = os.path.join(folder, "a.htbk"), os.path.join(folder, "a.dump")
            with open(source, "wb") as out:
                out.write(sealed(os.urandom(500))[:-3])
            with self.assertRaises(crypto.BackupFileError):
                crypto.decrypt_file(source, target, PASS)
            self.assertEqual(os.listdir(folder), ["a.htbk"])
            with open(target, "wb") as out:
                out.write(b"keep me")
            with self.assertRaisesMessage(crypto.BackupFileError, "already exists"):
                crypto.decrypt_file(source, target, PASS)


class StandAloneTests(SimpleTestCase):
    def test_the_file_opens_with_the_script_alone_without_django(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = os.path.join(folder, "a.htbk"), os.path.join(folder, "a.dump")
            with open(source, "wb") as out:
                out.write(sealed(b"the records"))
            env = {k: v for k, v in os.environ.items() if k != "DJANGO_SETTINGS_MODULE"}
            env["BACKUP_PASSPHRASE"] = PASS
            done = subprocess.run([sys.executable, "-I", crypto.__file__, "decrypt", source, target],
                                  capture_output=True, text=True, env=env, cwd=folder, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            with open(target, "rb") as result:
                self.assertEqual(result.read(), b"the records")
