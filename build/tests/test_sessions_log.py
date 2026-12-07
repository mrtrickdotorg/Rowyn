#!/usr/bin/env python3
"""Login accounting files on a stateless /var.

bootc-rootfs.sh deletes /var from the payload, so /run/utmp, /var/log/wtmp and
/var/log/btmp do not exist on a fresh boot: `who`, `w` and `last` are empty,
and sddm-helper logs "Failed to write utmpx: No such file or directory" on
every greeter start. A tmpfiles drop-in recreates them without truncating the
history they accumulate.
"""
from __future__ import annotations

from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]
CONF = ROOT / "shared/rowyn-sessions.conf"
CONTAINERFILE = ROOT / "Containerfile"
WORKFLOW = ROOT / ".github/workflows/build.yml"

EXPECTED = (
    "f /run/utmp 0664 root utmp -",
    "f /var/log/wtmp 0664 root utmp -",
    "f /var/log/btmp 0660 root utmp -",
)


class SessionsLogTests(unittest.TestCase):
    def test_tmpfiles_rules_cover_every_login_accounting_file(self):
        rules = [
            line.strip()
            for line in CONF.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertEqual(rules, list(EXPECTED))

    def test_rules_only_create_and_never_truncate(self):
        lines = [
            line.strip()
            for line in CONF.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        for line in lines:
            self.assertTrue(line.startswith("f "), line)

    def test_containerfile_installs_the_rules(self):
        text = CONTAINERFILE.read_text(encoding="utf-8")
        self.assertIn(
            "/ctx/shared/rowyn-sessions.conf /usr/lib/tmpfiles.d/rowyn-sessions.conf", text)

    def test_image_smoke_checks_the_rules(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("test -s /usr/lib/tmpfiles.d/rowyn-sessions.conf", text)
        self.assertIn(EXPECTED[0], text)


if __name__ == "__main__":
    unittest.main()
