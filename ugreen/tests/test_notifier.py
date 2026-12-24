"""Headers of the notification emails."""
import os
import sys
import unittest
from unittest import mock

UGREEN = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
SRC = os.environ.get("ICS_PKG_DIR") or os.path.join(os.path.dirname(UGREEN), "spk", "icloudsync", "src")
sys.path[:0] = [os.path.join(SRC, "lib"), os.path.join(SRC, "lib", "vendor")]

import notifier


class EmailHeaders(unittest.TestCase):
    def send(self, sender, username="user@example.com"):
        cfg = {"host": "smtp.example.com", "security": "none", "username": username,
               "sender": sender, "recipients": "to@example.org"}
        with mock.patch.object(notifier, "_admin", return_value=True), \
                mock.patch.object(notifier.socket, "gethostname", return_value="box"), \
                mock.patch.object(notifier.smtplib, "SMTP") as smtp:
            notifier.send_email(cfg, "Subject", "Body", "admin", password="x")
        return smtp.return_value.send_message.call_args[0][0]

    def test_sender(self):
        for sender, username, name, address in (
                ("", "user@example.com", "iCloud Sync", "user@example.com"),
                ("other@example.net", "user@example.com", "iCloud Sync", "other@example.net"),
                ("NAS <other@example.net>", "user@example.com", "NAS", "other@example.net"),
                ('"Müller, NAS" <other@example.net>', "user@example.com", "Müller, NAS", "other@example.net"),
                ("<other@example.net>", "user@example.com", "iCloud Sync", "other@example.net"),
                ("Icloudsync", "user@example.com", "Icloudsync", "user@example.com"),
                ("", "user", "iCloud Sync", "icloudsync@box")):
            with self.subTest(sender=sender, username=username):
                msg = self.send(sender, username)
                found = msg["From"].addresses
                self.assertEqual([(a.display_name, a.addr_spec) for a in found], [(name, address)])
                self.assertTrue(msg["Message-ID"].endswith("@%s>" % address.split("@")[1]))


if __name__ == "__main__":
    unittest.main()
