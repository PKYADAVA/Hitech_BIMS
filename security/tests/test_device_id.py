"""The ID a phone is locked by is shown to the people who manage the locks."""
from .base import Base, Phone


class DeviceIdTests(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(Phone("a1b2c3d4e5f60718").sign_in().status_code, 200)

    def test_it_is_on_the_signed_in_list_and_the_phone_list(self):
        sessions = self.data(self.admin().get("security/sessions"))["rows"]
        devices = self.data(self.admin().get("security/devices"))["rows"]
        self.assertIn("a1b2c3d4e5f60718", [r["device_uuid"] for r in sessions])
        self.assertIn("a1b2c3d4e5f60718", [r["device_uuid"] for r in devices])

    def test_it_can_be_searched_for(self):
        found = self.data(self.admin().get("security/devices?search=e5f607"))["rows"]
        self.assertEqual([r["device_uuid"] for r in found], ["a1b2c3d4e5f60718"])
        found = self.data(self.admin().get("security/sessions?search=e5f607"))["rows"]
        self.assertEqual([r["username"] for r in found], ["asha"])

    def test_the_locked_phone_is_named_with_its_id(self):
        self.rule(lock_to_one_phone=True)
        # The lock takes the next phone to sign in.
        self.assertEqual(Phone("a1b2c3d4e5f60718").sign_in().status_code, 200)
        row = next(r for r in self.data(self.admin().get("security/signin-rules"))["rows"]
                   if r["username"] == "asha")
        self.assertEqual(row["locked_device_uuid"], "a1b2c3d4e5f60718")

    def test_it_is_in_the_downloads(self):
        for path in ("devices/export", "sessions/export"):
            answer = self.admin().get(f"security/{path}")
            self.assertEqual(answer.status_code, 200)
            text = answer.content.decode()
            self.assertIn("Device ID", text.splitlines()[0])
            self.assertIn("a1b2c3d4e5f60718", text)
