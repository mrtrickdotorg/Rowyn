#!/usr/bin/env python3
"""Contracts for the installer ISO smoke test (build/iso-smoke*.sh).

Run: python3 -B -m unittest discover -s build/tests -v

The QEMU run itself needs ovmf, xorriso, mkfs.ext4 and a real ISO, so these
tests drive the harness with stub tools: they cover the boot parameters, the
verdict logic, the failure diagnosis and the workflow gate, and leave the one
thing they cannot fake — an actual bootc import — to CI.
"""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "build/iso-smoke.sh"
GUEST = ROOT / "build/iso-smoke-guest.sh"
WORKFLOW = ROOT / ".github/workflows/installer-iso.yml"

FAKE_XORRISO = r'''#!/usr/bin/env python3
import pathlib, sys
args = sys.argv[1:]
for index, arg in enumerate(args):
    if arg == "-extract":
        pathlib.Path(args[index + 2]).write_bytes(b"fake live media")
'''
FAKE_MKFS = r'''#!/usr/bin/env python3
import pathlib, sys
pathlib.Path(sys.argv[-1]).write_bytes(b"\x00" * 4096)
'''
# Stands in for qemu-system-x86_64: writes the serial console the real VM
# would produce, then exits or stays alive like a hung guest.
FAKE_QEMU = r'''#!/usr/bin/env python3
import os, pathlib, sys, time
args = sys.argv[1:]
for index, arg in enumerate(args):
    if arg == "-serial" and args[index + 1].startswith("file:"):
        pathlib.Path(args[index + 1].split(":", 1)[1]).write_text(
            os.environ.get("FAKE_SERIAL_TEXT", ""))
if os.environ.get("FAKE_QEMU_SLEEP"):
    time.sleep(float(os.environ["FAKE_QEMU_SLEEP"]))
sys.exit(int(os.environ.get("FAKE_QEMU_EXIT", "0")))
'''

SIGNATURE_FAILURE = (
    "Authenticating composefs image: Preparing import: Fetching manifest\n"
    "failed to invoke method OpenImage: None of the signatures were accepted\n"
    "invalid signature when validating ASN.1 encoded signature\n"
    "ROWYN-SMOKE-RESULT failed status=1\n"
)


class SmokeHarnessTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="rowyn-iso-smoke-test-")
        self.root = Path(self.scratch.name)
        self.iso = self.root / ("rowyn-custom-installer-" + "a" * 40 + ".iso")
        self.iso.write_bytes(b"iso")
        self.iso.with_suffix(".json").write_text(
            '{"source_digest": "sha256:' + "b" * 64 + '"}\n')
        tools = self.root / "tools"
        tools.mkdir()
        for name, body in (("xorriso", FAKE_XORRISO), ("mkfs.ext4", FAKE_MKFS),
                           ("qemu-system-x86_64", FAKE_QEMU)):
            tool = tools / name
            tool.write_text(body)
            tool.chmod(0o755)
        self.tools = tools
        for name in ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd"):
            (self.root / name).write_bytes(b"firmware")
        self.evidence = self.root / "evidence"

    def tearDown(self):
        self.scratch.cleanup()

    def run_harness(self, serial="", timeout="60", sleep="", exit_code="0", boot_timeout="1800",
                    boot_only="0"):
        env = dict(
            os.environ,
            ROWYN_SMOKE_QEMU=str(self.tools / "qemu-system-x86_64"),
            ROWYN_SMOKE_XORRISO=str(self.tools / "xorriso"),
            ROWYN_SMOKE_MKFS=str(self.tools / "mkfs.ext4"),
            ROWYN_SMOKE_WORKDIR=str(self.root / "work"),
            ROWYN_SMOKE_EVIDENCE=str(self.evidence),
            ROWYN_SMOKE_TIMEOUT=timeout,
            ROWYN_SMOKE_BOOT_TIMEOUT=boot_timeout,
            ROWYN_SMOKE_BOOT_ONLY=boot_only,
            ROWYN_SMOKE_POLL="1",
            OVMF_CODE=str(self.root / "OVMF_CODE_4M.fd"),
            OVMF_VARS=str(self.root / "OVMF_VARS_4M.fd"),
            FAKE_SERIAL_TEXT=serial,
            FAKE_QEMU_SLEEP=sleep,
            FAKE_QEMU_EXIT=exit_code,
        )
        return subprocess.run(
            ["/bin/bash", str(HARNESS), str(self.iso)],
            env=env, capture_output=True, text=True, timeout=120)

    def test_success_marker_passes_and_records_evidence(self):
        result = self.run_harness(
            serial="ROWYN-SMOKE guest: source=ghcr.io/mrtrickdotorg/rowyn@sha256:"
                   + "b" * 64 + "\nROWYN-SMOKE-RESULT ok source=ghcr.io/mrtrickdotorg/rowyn@sha256:"
                   + "b" * 64 + "\n")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("verdict=ok", (self.evidence / "iso-smoke-report.txt").read_text())
        self.assertIn("source_digest=sha256:" + "b" * 64,
                      (self.evidence / "iso-smoke-report.txt").read_text())
        self.assertTrue((self.evidence / "serial.log").is_file())

    def test_signature_rejection_fails_and_names_the_policy(self):
        result = self.run_harness(serial=SIGNATURE_FAILURE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not complete (failed)", result.stderr)
        self.assertIn("None of the signatures were accepted", result.stderr)
        self.assertIn("::error::", result.stderr)
        self.assertIn("keys/update.pub", result.stderr)
        self.assertIn("verdict=failed", (self.evidence / "iso-smoke-report.txt").read_text())

    def test_guest_that_never_reports_times_out(self):
        result = self.run_harness(serial="booting...\n", timeout="2", sleep="60")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out after 2s", result.stderr)
        self.assertIn("verdict=timeout", (self.evidence / "iso-smoke-report.txt").read_text())

    def test_boot_only_mode_proves_the_live_system_without_installing(self):
        result = self.run_harness(
            boot_only="1",
            serial="ROWYN-SMOKE guest: source=ghcr.io/mrtrickdotorg/rowyn@sha256:"
                   + "b" * 64 + " target=ghcr.io/mrtrickdotorg/rowyn:stable disk=/dev/vda\n"
                   "ROWYN-SMOKE-RESULT boot-ok source=ghcr.io/mrtrickdotorg/rowyn@sha256:"
                   + "b" * 64 + "\n")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("booted and reached the smoke script", result.stdout)
        self.assertIn(
            'systemd.run="/bin/bash /mnt/iso-smoke-guest.sh /dev/vda boot-only"',
            (self.evidence / "cmdline").read_text())
        self.assertIn("verdict=boot-ok",
                      (self.evidence / "iso-smoke-report.txt").read_text())

    def test_boot_only_mode_still_fails_when_the_guest_never_runs(self):
        result = self.run_harness(boot_only="1", serial="BdsDxe: nothing to boot\n",
                                  timeout="600", sleep="60", boot_timeout="2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("never reached the smoke script", result.stderr)

    def test_a_vm_that_never_reaches_the_guest_fails_fast(self):
        result = self.run_harness(serial="BdsDxe: no bootable option or device was found.\n",
                                  timeout="600", sleep="60", boot_timeout="2")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("never reached the smoke script within 2s", result.stderr)
        self.assertIn("verdict=boot-timeout",
                      (self.evidence / "iso-smoke-report.txt").read_text())

    def test_vm_exit_without_a_result_is_a_failure(self):
        result = self.run_harness(serial="Kernel panic - not syncing: VFS\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not complete (vm-exited)", result.stderr)
        self.assertIn("Kernel panic", result.stderr)

    def test_boot_parameters_use_the_iso_live_media_and_run_the_guest(self):
        result = self.run_harness(serial="ROWYN-SMOKE-RESULT ok\n")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        cmdline = (self.evidence / "cmdline").read_text()
        for token in ("boot=casper", "live-media-path=/casper",
                      "systemd.unit=multi-user.target",
                      'systemd.run="/bin/mount -o ro LABEL=ROWYN_SMOKE /mnt"',
                      'systemd.run="/bin/bash /mnt/iso-smoke-guest.sh /dev/vda"',
                      "systemd.wants=kernel-command-line.service",
                      "systemd.run_success_action=poweroff",
                      "systemd.run_failure_action=poweroff"):
            self.assertIn(token, cmdline)

    def test_harness_boots_a_file_disk_and_never_a_host_device(self):
        text = HARNESS.read_text()
        self.assertIn('target_disk="$work/disk.img"', text)
        self.assertIn('truncate -s "${DISK_GIB}G" "$target_disk"', text)
        self.assertIn('[ -f "$target_disk" ]', text)
        self.assertIn('-drive file="$iso",media=cdrom,readonly=on', text)
        self.assertIn('-accel "$accel"', text)
        self.assertIn("tcg,thread=multi", text)
        self.assertIn("-no-reboot", text)
        self.assertIn("-serial \"file:$work/serial.log\"", text)
        self.assertNotIn("-daemonize", text)
        # The guest script travels over a read-only image; no shell typing.
        self.assertIn("-L ROWYN_SMOKE -d", text)


class GuestScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = GUEST.read_text()

    def test_uses_the_shipped_typed_helper_instead_of_a_rebuilt_bootc_argv(self):
        # The port's argv (--enforce-container-sigpolicy, --composefs-backend,
        # --karg=..., --bootloader=systemd) lives in the helper; duplicating it
        # here would let the smoke test drift from the installer it gates.
        self.assertIn('"$helper" --operation bootc-install', self.text)
        self.assertIn('"kind":"bootc_install"', self.text)
        self.assertIn('"subcommand":"to-disk"', self.text)
        self.assertIn('"wipe":true', self.text)
        self.assertNotIn("bootc install", self.text)
        self.assertNotIn("--enforce-container-sigpolicy", self.text)
        self.assertNotIn("--composefs-backend", self.text)

    def test_installs_the_iso_own_source_without_a_hard_coded_digest(self):
        self.assertIn("env_file=/etc/rowyn-installer.env", self.text)
        self.assertIn('. "$env_file"', self.text)
        self.assertIn("ROWYN_SOURCE_IMAGE", self.text)
        self.assertIn("ROWYN_TARGET_IMAGE", self.text)
        # The only image references come from the ISO's environment file: no
        # pinned digest and no mutable tag live in the smoke test itself.
        self.assertNotRegex(self.text, r"@sha256:[0-9a-f]{64}")
        self.assertNotIn("rowyn:stable", self.text)

    def test_checks_the_live_policy_before_installing(self):
        self.assertIn("/etc/containers/policy.json", self.text)
        self.assertIn("/usr/share/rowyn/update.pub", self.text)
        self.assertIn("policy_does_not_require_the_update_key", self.text)
        self.assertIn("not_a_block_device_", self.text)

    def test_boot_only_exits_before_the_install_operation(self):
        self.assertIn('if [ "${2:-}" = boot-only ]', self.text)
        self.assertIn("ROWYN-SMOKE-RESULT boot-ok", self.text)
        self.assertLess(self.text.index("ROWYN-SMOKE-RESULT boot-ok"),
                        self.text.index("--operation bootc-install"))

    def test_every_path_ends_with_one_machine_readable_result(self):
        self.assertIn("ROWYN-SMOKE-RESULT ok", self.text)
        self.assertIn("ROWYN-SMOKE-RESULT failed", self.text)
        self.assertIn("exec >/dev/console 2>&1", self.text)


class WorkflowGateTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(WORKFLOW.read_text())
        self.steps = self.workflow["jobs"]["iso"]["steps"]
        self.names = [step.get("name", "") for step in self.steps]

    def test_smoke_runs_after_the_build_and_before_signing_and_publishing(self):
        smoke = self.names.index("Boot the installer ISO in QEMU and import the payload")
        self.assertGreater(smoke, self.names.index("Build custom installer ISO"))
        self.assertLess(smoke, self.names.index("ISO summary, checksums, and signature"))
        self.assertLess(smoke, self.names.index("Upload ISO to Cloudflare R2"))
        self.assertLess(smoke, self.names.index("Sign R2 copies of the ISO checksum"))
        self.assertEqual(self.steps[smoke]["env"]["ROWYN_SMOKE_EVIDENCE"], "output/iso-smoke")
        self.assertIn("./build/iso-smoke.sh", self.steps[smoke]["run"])
        for package in ("qemu-system-x86", "ovmf", "e2fsprogs", "xorriso"):
            self.assertIn(package, self.steps[smoke]["run"])

    def test_an_unbootable_vm_fails_in_twenty_minutes_not_the_install_budget(self):
        smoke = self.steps[self.names.index("Boot the installer ISO in QEMU and import the payload")]
        boot_timeout = int(smoke["env"]["ROWYN_SMOKE_BOOT_TIMEOUT"])
        total_timeout = int(smoke["env"]["ROWYN_SMOKE_TIMEOUT"])
        self.assertEqual(boot_timeout, 1200)
        self.assertEqual(total_timeout, 7200)
        # The boot watchdog only applies until the guest speaks on the console;
        # after that the install budget alone decides, so a slow but real
        # import is not cut off at twenty minutes.
        script = (ROOT / "build/iso-smoke.sh").read_text()
        self.assertIn(">= BOOT_TIMEOUT )) && ! grep -aq 'ROWYN-SMOKE'", script)

    def test_the_long_install_has_room_in_the_job_timeout(self):
        self.assertGreaterEqual(self.workflow["jobs"]["iso"]["timeout-minutes"], 300)
        self.assertGreaterEqual(int(
            (ROOT / "build/iso-smoke.sh").read_text().split(
                'TIMEOUT="${ROWYN_SMOKE_TIMEOUT:-')[1].split("}")[0]), 3600)

    def test_smoke_evidence_uploads_without_gating_the_artifact(self):
        step = next(step for step in self.steps
                    if step.get("name") == "Upload ISO smoke evidence")
        self.assertIn("!cancelled()", step["if"])
        self.assertEqual(step["with"]["path"], "output/iso-smoke/")
        self.assertEqual(step["with"]["if-no-files-found"], "warn")

    def test_iso_script_changes_trigger_the_iso_workflow(self):
        paths = self.workflow[True]["push"]["paths"]
        for entry in ("build/iso-smoke.sh", "build/iso-smoke-guest.sh", "build/tests/**"):
            self.assertIn(entry, paths)


if __name__ == "__main__":
    unittest.main()
