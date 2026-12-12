#!/usr/bin/env python3
"""A dead greeter must leave readable evidence.

SDDM stays active with no greeter on screen, and the greeter's stderr goes to
the system journal a regular account cannot read. The diagnostic snapshot is
what turns "black screen" into "the greeter's PAM account phase failed" without
a support round trip.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shared/rowyn-greeter-diagnostics"
SERVICE = ROOT / "shared/rowyn-greeter-diagnostics.service"
TIMER = ROOT / "shared/rowyn-greeter-diagnostics.timer"
CONTAINERFILE = ROOT / "Containerfile"
WORKFLOW = ROOT / ".github/workflows/build.yml"

SYSTEMCTL = """#!/bin/sh
echo active
"""
PASSWD = """#!/bin/sh
echo "sddm L 2026-12-07 -1 -1 -1 -1"
"""
LOGINCTL = """#!/bin/sh
case "${1:-}" in
  list-sessions) cat "$FAKE_SESSIONS" ;;
  show-session)
    while IFS='|' read -r id type class active service; do
      [ "$id" = "${2:-}" ] || continue
      echo "Type=$type"; echo "Class=$class"; echo "Active=$active"; echo "Service=$service"
      exit 0
    done < "$FAKE_SESSIONS_DETAIL"
    exit 1 ;;
esac
exit 0
"""
JOURNALCTL = """#!/bin/sh
printf '%s\\n' "Dec 07 host sddm[1625]: Greeter starting..." \\
  "Dec 07 host sddm-helper[1652]: pam_unix(sddm-greeter:account): expired password" \\
  "Dec 07 host sddm[1625]: Greeter stopped. SDDM::Auth::HELPER_AUTH_ERROR" \\
  "Dec 07 host unrelated: nothing to see"
"""

GREETER_ROWS = "2 1000 sddm seat0 tty1\n"
GREETER_DETAIL = "2|wayland|greeter|yes|sddm\n"
TTY_ROWS = "1 1000 mrtrick seat0 tty2\n"
TTY_DETAIL = "1|tty|user|yes|login\n"


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rowyn-greeter-diag-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        for name, body in (("systemctl", SYSTEMCTL), ("passwd", PASSWD),
                           ("loginctl", LOGINCTL), ("journalctl", JOURNALCTL)):
            path = self.bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)
        self.log = self.dir / "log" / "greeter.log"

    def run_helper(self, rows, detail):
        sessions = self.dir / "sessions"
        sessions.write_text(rows, encoding="utf-8")
        details = self.dir / "details"
        details.write_text(detail, encoding="utf-8")
        env = dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}",
                   ROWYN_GREETER_LOG=str(self.log),
                   FAKE_SESSIONS=str(sessions),
                   FAKE_SESSIONS_DETAIL=str(details))
        return subprocess.run(["python3", str(HELPER)], env=env,
                              capture_output=True, text=True)

    def test_a_live_greeter_is_recorded_as_present(self):
        result = self.run_helper(GREETER_ROWS, GREETER_DETAIL)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("greeter or display-manager session present", text)
        self.assertIn("class=greeter", text)
        self.assertIn("service=sddm", text)
        self.assertIn("sddm L 2026-12-07", text)

    def test_a_dead_greeter_records_the_journal_evidence(self):
        result = self.run_helper(TTY_ROWS, TTY_DETAIL)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.log.read_text(encoding="utf-8")
        self.assertIn("NO greeter or display-manager session", text)
        self.assertIn("HELPER_AUTH_ERROR", text)
        self.assertIn("expired password", text)
        self.assertNotIn("nothing to see", text)

    def test_the_snapshot_is_readable_and_bounded(self):
        self.run_helper(TTY_ROWS, TTY_DETAIL)
        self.assertEqual(stat.S_IMODE(self.log.stat().st_mode) & 0o777, 0o644)
        self.assertLessEqual(self.log.stat().st_size, 96 * 1024 + 64)
        self.assertFalse(self.log.with_suffix(".tmp").exists())

    def test_missing_tools_do_not_crash_the_snapshot(self):
        for name in ("loginctl", "journalctl", "passwd", "systemctl"):
            (self.bin / name).unlink()
        result = self.run_helper("", "")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.log.exists())


class DiagnosticsWiringTests(unittest.TestCase):
    def test_timer_runs_it_once_per_boot(self):
        text = TIMER.read_text(encoding="utf-8")
        self.assertIn("OnBootSec=45s", text)
        self.assertIn("WantedBy=timers.target", text)
        self.assertIn("Unit=rowyn-greeter-diagnostics.service", text)

    def test_service_runs_after_the_desktop_target(self):
        text = SERVICE.read_text(encoding="utf-8")
        self.assertIn("After=graphical.target", text)
        self.assertIn("ExecStart=/usr/libexec/rowyn-greeter-diagnostics", text)
        self.assertIn("Type=oneshot", text)

    def test_containerfile_installs_and_enables_the_timer(self):
        text = CONTAINERFILE.read_text(encoding="utf-8")
        self.assertIn(
            "/ctx/shared/rowyn-greeter-diagnostics /usr/libexec/rowyn-greeter-diagnostics", text)
        self.assertIn("rowyn-greeter-diagnostics.timer", text)

    def test_image_smoke_checks_it(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("test -x /usr/libexec/rowyn-greeter-diagnostics", text)
        self.assertIn(
            "test -L /etc/systemd/system/timers.target.wants/rowyn-greeter-diagnostics.timer", text)


if __name__ == "__main__":
    unittest.main()
