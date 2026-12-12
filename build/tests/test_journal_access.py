#!/usr/bin/env python3
"""Interactive users must be able to read the boot journal.

Ubuntu's journal is readable through the adm/systemd-journal groups; Rowyn's
installer grants neither, so `journalctl` shows only the current session and
rowyn-report's journal section reads as an all-clear on a broken boot. The
helper adds the groups at every boot (membership applies to the next login) and
must never fail the boot.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shared/rowyn-journal-access"
UNIT = ROOT / "shared/rowyn-journal-access.service"
CONTAINERFILE = ROOT / "Containerfile"
WORKFLOW = ROOT / ".github/workflows/build.yml"

PASSWD = """root:x:0:0:root:/root:/bin/bash
daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin
mrtrick:x:1000:1000::/var/home/mrtrick:/bin/bash
nobody:x:65534:65534::/nonexistent:/usr/sbin/nologin
"""

GETENT = """#!/bin/sh
[ "${1:-}" = group ] || exit 2
case "${2:-}" in adm|systemd-journal|lpadmin) echo "${2}:x:1:"; exit 0 ;; esac
exit 2
"""

ID = """#!/bin/sh
echo "id $*" >> "$FAKE_CALLS"
[ "${1:-}" = -nG ] || exit 2
printf '%s\\n' "$FAKE_HELD"
"""

USERMOD = """#!/bin/sh
echo "usermod $*" >> "$FAKE_CALLS"
[ "${FAKE_USERMOD_FAILS:-0}" = 1 ] && exit 1
exit 0
"""


class JournalAccessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rowyn-journal-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        for name, body in (("getent", GETENT), ("id", ID), ("usermod", USERMOD)):
            path = self.bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)
        self.passwd = self.dir / "passwd"
        self.passwd.write_text(PASSWD, encoding="utf-8")
        self.calls = self.dir / "calls"

    def run_helper(self, held="mrtrick adm", usermod_fails="0", passwd=None):
        env = dict(os.environ,
                   PATH=f"{self.bin}:{os.environ['PATH']}",
                   ROWYN_PASSWD_FILE=str(passwd or self.passwd),
                   FAKE_CALLS=str(self.calls),
                   FAKE_HELD=held,
                   FAKE_USERMOD_FAILS=usermod_fails)
        return subprocess.run(["sh", str(HELPER)], env=env,
                              capture_output=True, text=True)

    def the_calls(self):
        return self.calls.read_text(encoding="utf-8") if self.calls.exists() else ""

    def test_interactive_user_gets_the_missing_groups_only(self):
        result = self.run_helper(held="mrtrick adm")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.the_calls()
        # adm is already held, so only the other two are added.
        self.assertIn("usermod -aG systemd-journal,lpadmin mrtrick", calls)
        self.assertIn("added mrtrick to systemd-journal,lpadmin", result.stderr)

    def test_a_fully_provisioned_user_is_left_alone(self):
        result = self.run_helper(held="mrtrick adm systemd-journal lpadmin")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("usermod", self.the_calls())
        self.assertEqual(result.stderr, "")

    def test_system_accounts_and_nologin_shells_are_skipped(self):
        passwd = self.dir / "system-passwd"
        passwd.write_text(
            "daemon:x:1:1::/:/usr/sbin/nologin\n"
            "svc:x:999:999::/:/bin/bash\n"
            "nobody:x:65534:65534::/:/usr/sbin/nologin\n"
            "root:x:0:0::/root:/bin/bash\n", encoding="utf-8")
        result = self.run_helper(held="", passwd=passwd)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("usermod", self.the_calls())

    def test_a_failed_usermod_is_reported_and_never_fails_the_unit(self):
        result = self.run_helper(held="mrtrick", usermod_fails="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("could not add mrtrick", result.stderr)
        self.assertIn("journal may stay unreadable", result.stderr)

    def test_no_candidate_group_is_not_an_error(self):
        (self.bin / "getent").write_text("#!/bin/sh\nexit 2\n", encoding="utf-8")
        result = self.run_helper()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to do", result.stderr)


class JournalAccessWiringTests(unittest.TestCase):
    def test_unit_is_a_boot_oneshot_ordered_before_the_desktop(self):
        text = UNIT.read_text(encoding="utf-8")
        self.assertIn("Type=oneshot", text)
        self.assertIn("Before=display-manager.service", text)
        self.assertIn("ExecStart=/usr/libexec/rowyn-journal-access", text)
        self.assertIn("WantedBy=multi-user.target", text)

    def test_containerfile_installs_and_enables_it(self):
        text = CONTAINERFILE.read_text(encoding="utf-8")
        self.assertIn("/ctx/shared/rowyn-journal-access /usr/libexec/rowyn-journal-access", text)
        self.assertIn("rowyn-journal-access.service", text)
        self.assertIn("rowyn-journal-access.service rowyn-greeter-diagnostics.timer", text)

    def test_helper_is_executable(self):
        self.assertEqual(stat.S_IMODE(HELPER.stat().st_mode) & 0o111, 0o111)

    def test_image_smoke_checks_it(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("test -x /usr/libexec/rowyn-journal-access", text)
        self.assertIn(
            "test -L /etc/systemd/system/multi-user.target.wants/rowyn-journal-access.service", text)


if __name__ == "__main__":
    unittest.main()
