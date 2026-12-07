#!/usr/bin/env python3
"""The SDDM greeter account must never fail PAM's account phase.

systemd-sysusers creates `sddm` with a shadow record whose last-change date
is 0. pam_unix reads that as an expired password and enforces the change for
the greeter too, so sddm-helper exits 1 and SDDM stops the greeter:

    pam_unix(sddm-greeter:account): expired password for user sddm (root enforced)
    Greeter stopped. SDDM::Auth::HELPER_AUTH_ERROR

The machine then boots to a black VT 1 with no login screen, and logind
restores that same dead VT on resume from suspend. These tests pin the
repair helper and its wiring; they do not touch the real /etc/shadow.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shared/rowyn-greeter-account"
DROP_IN = ROOT / "shared/rowyn-greeter-account.conf"
CONTAINERFILE = ROOT / "Containerfile"
WORKFLOW = ROOT / ".github/workflows/build.yml"

FAKE = {
    "getent": """#!/bin/sh
echo "getent $*" >> "$FAKE_CALLS"
[ "${1:-}" = passwd ] || exit 2
[ "${2:-}" = "$FAKE_USER_EXISTS" ] || exit 2
printf '%s:x:103:103:SDDM Greeter Account:/var/lib/sddm:/bin/false\\n' "$2"
""",
    "passwd": """#!/bin/sh
echo "passwd $*" >> "$FAKE_CALLS"
[ "${1:-}" = -S ] && { printf '%s %s 01/01/2026 0 99999 7 -1\\n' "${2:-}" "$FAKE_STATE"; exit 0; }
exit 0
""",
    "chage": """#!/bin/sh
echo "chage $*" >> "$FAKE_CALLS"
for arg in "$@"; do
    # The image's shadow-utils no longer ships -m/--mindays; passing it makes
    # the real chage print usage and exit 2, which silently broke the repair.
    [ "$arg" = "-m" ] && { echo "Usage: chage [options] LOGIN" >&2; exit 2; }
done
if [ "${1:-}" = -l ]; then
    printf 'Last password change                                    : Jan 01, 1970\\n'
    printf 'Password expires                                        : %s\\n' "$FAKE_EXPIRES"
    exit 0
fi
exit 0
""",
}


class GreeterAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="rowyn-greeter-account-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for name, body in FAKE.items():
            path = self.bin / name
            path.write_text(body, encoding="utf-8")
            path.chmod(0o755)
        self.calls = self.root / "calls"

    def run_helper(self, *, state="NP", expires="never", exists="sddm"):
        env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            ROWYN_GREETER_USER="sddm",
            FAKE_CALLS=str(self.calls),
            FAKE_STATE=state,
            FAKE_EXPIRES=expires,
            FAKE_USER_EXISTS=exists,
        )
        return subprocess.run(
            ["sh", str(HELPER)], text=True, capture_output=True, env=env)

    def called(self):
        if not self.calls.exists():
            return ""
        return textwrap.dedent(self.calls.read_text(encoding="utf-8"))

    def test_sysusers_style_record_is_locked_and_never_expires(self):
        # The real failure: last change 0, read back as 1970-01-01 and expired.
        result = self.run_helper(state="NP", expires="Jan 01, 1970")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.called()
        self.assertIn("passwd -l sddm", calls)
        self.assertIn("chage -d", calls)
        self.assertIn("-M -1", calls)
        self.assertIn("-E -1", calls)
        self.assertIn("normalised sddm", result.stderr)

    def test_expired_but_already_locked_only_gets_the_expiry_repair(self):
        result = self.run_helper(state="L", expires="Jan 01, 1970")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.called()
        self.assertNotIn("passwd -l", calls)
        self.assertIn("chage -d", calls)

    def test_a_locked_never_expiring_account_is_left_untouched(self):
        result = self.run_helper(state="L", expires="never")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("chage -d", self.called())
        self.assertEqual(result.stderr, "")

    def test_a_deliberate_password_is_reported_not_removed(self):
        result = self.run_helper(state="P", expires="never")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.called()
        self.assertNotIn("passwd -l", calls)
        self.assertNotIn("chage -d", calls)
        self.assertIn("leaving the account alone", result.stderr)

    def test_missing_account_is_not_an_error(self):
        result = self.run_helper(exists="someone-else")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("nothing to normalise", result.stderr)
        self.assertNotIn("chage -d", self.called())

    def test_repair_avoids_chage_flags_this_image_rejects(self):
        # shadow-utils here dropped -m/--mindays: chage prints usage and exits 2,
        # the expiry is never written, and the greeter keeps failing PAM.
        text = HELPER.read_text(encoding="utf-8")
        self.assertNotIn("-m 0", text)
        self.assertNotIn("--mindays", text)
        result = self.run_helper(state="NP", expires="Jan 01, 1970")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("normalised sddm", result.stderr)
        self.assertNotIn("Usage:", self.called())

    def test_a_failing_chage_is_reported_but_never_fails_the_unit(self):
        (self.bin / "chage").write_text(
            "#!/bin/sh\necho \"$@\" >> \"$FAKE_CALLS\"\n"
            "[ \"${1:-}\" = -l ] && exit 0\nexit 1\n", encoding="utf-8")
        result = self.run_helper(state="NP", expires="Jan 01, 1970")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("could not normalise", result.stderr)
        self.assertIn("will keep failing PAM", result.stderr)


class GreeterAccountWiringTests(unittest.TestCase):
    def test_helper_is_executable_and_shell_valid(self):
        self.assertEqual(
            stat.S_IMODE(HELPER.stat().st_mode) & 0o111, 0o111)
        result = subprocess.run(
            ["sh", "-n", str(HELPER)], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_drop_in_runs_before_sddm_and_tolerates_failure(self):
        text = DROP_IN.read_text(encoding="utf-8")
        self.assertIn("ExecStartPre=-/usr/libexec/rowyn-greeter-account", text)
        # Ordering is the installed unit's drop-in name: systemd runs
        # ExecStartPre in drop-in order, so the account repair lands after the
        # 50- configuration restore and before the daemon starts.
        containerfile = CONTAINERFILE.read_text(encoding="utf-8")
        self.assertIn("sddm.service.d/51-rowyn-greeter-account.conf", containerfile)

    def test_containerfile_installs_helper_drop_in_and_normalises_at_build(self):
        text = CONTAINERFILE.read_text(encoding="utf-8")
        self.assertIn(
            "/ctx/shared/rowyn-greeter-account /usr/libexec/rowyn-greeter-account", text)
        self.assertIn(
            "/usr/lib/systemd/system/sddm.service.d/51-rowyn-greeter-account.conf", text)
        self.assertIn(
            "ROWYN_GREETER_USER=sddm /usr/libexec/rowyn-greeter-account", text)
        self.assertLess(
            text.index("install -Dm755 /ctx/shared/rowyn-greeter-account"),
            text.index("ROWYN_GREETER_USER=sddm /usr/libexec/rowyn-greeter-account"))

    def test_image_smoke_checks_the_account_and_the_repair(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        for needle in (
            "test -x /usr/libexec/rowyn-greeter-account",
            "51-rowyn-greeter-account.conf",
            'passwd -S sddm | grep -Eq "^sddm L "',
        ):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
