#!/usr/bin/env python3
"""Contracts for the installer ISO smoke test (build/iso-smoke*.sh).

Run: python3 -B -m unittest discover -s build/tests -v

The QEMU run itself needs ovmf, xorriso, mkfs.ext4 and a real ISO, so these
tests drive the harness with stub tools: they cover the boot parameters, the
verdict logic, the failure diagnosis and the workflow gate, and leave the one
thing they cannot fake — an actual bootc import — to CI.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
HARNESS = ROOT / "build/iso-smoke.sh"
GUEST = ROOT / "build/iso-smoke-guest.sh"
NEGATIVE_GUEST = ROOT / "build/iso-smoke-guest-negative.sh"
NEGATIVE_KEY = ROOT / "build/tests/fixtures/negative-update.pub"
UPDATE_KEY = ROOT / "keys/update.pub"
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
# Stands in for skopeo inspect: the harness reads the payload digest's
# org.opencontainers.image.revision label from the registry, not from the ISO's
# filename. FAKE_SKOPEO_EXIT models an unreadable registry.
FAKE_SKOPEO = r'''#!/usr/bin/env python3
import json, os, sys
if int(os.environ.get("FAKE_SKOPEO_EXIT", "0")):
    sys.exit(int(os.environ["FAKE_SKOPEO_EXIT"]))
print(json.dumps({"Labels": {
    "org.opencontainers.image.revision": os.environ.get("FAKE_SKOPEO_REVISION", "unset")}}))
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
# What the negative guest prints before it drives the helper, so a positive
# failure in the same ISO cannot be mistaken for the negative control's.
NEGATIVE_MARKER = (
    "ROWYN-SMOKE negative: source=ghcr.io/mrtrickdotorg/rowyn@sha256:" + "b" * 64
    + " target=ghcr.io/mrtrickdotorg/rowyn:stable disk=/dev/vda\n"
    "ROWYN-SMOKE negative: /usr/share/rowyn/update.pub now carries a throwaway key; "
    "the install must fail the signature policy\n"
)


class SmokeHarnessTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="rowyn-iso-smoke-test-")
        self.root = Path(self.scratch.name)
        self.iso = self.root / ("rowyn-custom-installer-" + "a" * 40 + ".iso")
        self.iso.write_bytes(b"iso")
        self.metadata = self.iso.with_suffix(".json")
        self.digest = "sha256:" + "b" * 64
        self.write_metadata(self.digest)
        tools = self.root / "tools"
        tools.mkdir()
        for name, body in (("xorriso", FAKE_XORRISO), ("mkfs.ext4", FAKE_MKFS),
                           ("skopeo", FAKE_SKOPEO), ("qemu-system-x86_64", FAKE_QEMU)):
            tool = tools / name
            tool.write_text(body)
            tool.chmod(0o755)
        self.tools = tools
        for name in ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd"):
            (self.root / name).write_bytes(b"firmware")
        self.evidence = self.root / "evidence"

    def tearDown(self):
        self.scratch.cleanup()

    def write_metadata(self, digest):
        self.metadata.write_text(json.dumps({
            "source_image": "ghcr.io/mrtrickdotorg/rowyn@" + digest,
            "source_digest": digest,
        }))

    def run_harness(self, serial="", timeout="60", sleep="", exit_code="0", boot_timeout="1800",
                    boot_only="0", expect="ok", guest=None, negative_key=None,
                    revision="unset", skopeo_exit="0"):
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
            ROWYN_SMOKE_EXPECT=expect,
            ROWYN_SMOKE_POLL="1",
            OVMF_CODE=str(self.root / "OVMF_CODE_4M.fd"),
            OVMF_VARS=str(self.root / "OVMF_VARS_4M.fd"),
            FAKE_SERIAL_TEXT=serial,
            FAKE_QEMU_SLEEP=sleep,
            FAKE_QEMU_EXIT=exit_code,
            FAKE_SKOPEO_REVISION=revision,
            FAKE_SKOPEO_EXIT=skopeo_exit,
            PATH=str(self.tools) + ":" + os.environ.get("PATH", "/usr/bin:/bin"),
        )
        if guest is not None:
            env["ROWYN_SMOKE_GUEST"] = str(guest)
        if negative_key is not None:
            env["ROWYN_SMOKE_NEGATIVE_KEY"] = str(negative_key)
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
        self.assertTrue((self.evidence / "serial.log").is_file())

    def test_report_records_the_revision_the_iso_installs(self):
        # The name comes from source_sha and the payload from the digest; the
        # report says which commit the digest actually carries.
        revision = "d" * 40
        result = self.run_harness(serial="ROWYN-SMOKE-RESULT ok\n", revision=revision)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = (self.evidence / "iso-smoke-report.txt").read_text().splitlines()
        self.assertIn("revision=" + revision, report)
        self.assertIn("source_digest=" + self.digest, report)
        self.assertIn("installing revision: " + revision, result.stdout)

    def test_report_does_not_invent_a_revision_without_payload_metadata(self):
        self.metadata.unlink()
        result = self.run_harness(serial="ROWYN-SMOKE-RESULT ok\n", revision="d" * 40)
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = (self.evidence / "iso-smoke-report.txt").read_text().splitlines()
        self.assertIn("revision=unknown", report)
        self.assertIn("source_digest=unknown", report)

    def test_report_says_unknown_when_the_registry_cannot_be_read(self):
        result = self.run_harness(serial="ROWYN-SMOKE-RESULT ok\n", revision="d" * 40,
                                  skopeo_exit="1")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        report = (self.evidence / "iso-smoke-report.txt").read_text().splitlines()
        self.assertIn("revision=unknown", report)
        self.assertIn("source_digest=" + self.digest, report)

    def test_signature_rejection_fails_and_names_the_policy(self):
        result = self.run_harness(serial=SIGNATURE_FAILURE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("did not complete (failed)", result.stderr)
        self.assertIn("None of the signatures were accepted", result.stderr)
        self.assertIn("::error::", result.stderr)
        self.assertIn("keys/update.pub", result.stderr)
        self.assertIn("verdict=failed", (self.evidence / "iso-smoke-report.txt").read_text())

    def test_the_negative_run_passes_only_on_the_signature_rejection(self):
        result = self.run_harness(serial=NEGATIVE_MARKER + SIGNATURE_FAILURE,
                                  expect="sigpolicy")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("negative control requires", result.stdout)
        self.assertIn("verdict=rejected",
                      (self.evidence / "iso-smoke-report.txt").read_text())

    def test_the_negative_run_fails_when_the_install_fails_for_another_reason(self):
        # A registry timeout must not be read as the policy doing its job.
        serial = NEGATIVE_MARKER + "ROWYN-SMOKE-RESULT failed registry_unreachable\n"
        result = self.run_harness(serial=serial, expect="sigpolicy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not with the containers signature-policy rejection", result.stderr)
        self.assertIn("verdict=failed",
                      (self.evidence / "iso-smoke-report.txt").read_text())

    def test_the_negative_run_fails_when_the_install_succeeds_anyway(self):
        serial = NEGATIVE_MARKER + (
            "ROWYN-SMOKE-RESULT ok source=ghcr.io/mrtrickdotorg/rowyn@sha256:"
            + "b" * 64 + "\n")
        result = self.run_harness(serial=serial, expect="sigpolicy")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("negative control is broken", result.stderr)

    def test_the_negative_run_requires_the_swapped_key_evidence(self):
        # The positive guest's policy failure looks the same on the console; the
        # marker is what proves this boot actually replaced the trusted key.
        result = self.run_harness(serial=SIGNATURE_FAILURE, expect="sigpolicy")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("verdict=rejected",
                         (self.evidence / "iso-smoke-report.txt").read_text())

    def test_guest_that_never_reports_times_out(self):
        result = self.run_harness(serial="booting...\n", timeout="2", sleep="60")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("timed out after 2s", result.stderr)
        self.assertIn("verdict=timeout", (self.evidence / "iso-smoke-report.txt").read_text())

    def test_boot_only_mode_proves_the_live_system_without_installing(self):
        # The guest says hello and would go on to install; boot-only stops the
        # VM there, so no ROWYN-SMOKE-RESULT line ever appears.
        result = self.run_harness(
            boot_only="1", sleep="1",
            serial="ROWYN-SMOKE guest: source=ghcr.io/mrtrickdotorg/rowyn@sha256:"
                   + "b" * 64 + " target=ghcr.io/mrtrickdotorg/rowyn:stable disk=/dev/vda\n")
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertIn("booted and reached the smoke script", result.stdout)
        self.assertIn("verdict=boot-ok",
                      (self.evidence / "iso-smoke-report.txt").read_text())
        # Same guest command as a real run: boot-only is a harness decision.
        self.assertNotIn("boot-only", (self.evidence / "cmdline").read_text())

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
        self.assertIn('truncate -s "${DISK_GIB}G" "$work/disk.img"', text)
        self.assertIn('-drive file="$work/disk.img",format=raw,if=virtio', text)
        self.assertIn('-drive file="$iso",media=cdrom,readonly=on', text)
        self.assertIn("-serial \"file:$serial\"", text)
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
        self.assertNotIn("bootc install", self.text)
        self.assertNotIn("--enforce-container-sigpolicy", self.text)
        self.assertNotIn("--composefs-backend", self.text)

    def test_payload_is_the_flat_bootc_install_input_the_helper_deserializes(self):
        # `--operation bootc-install` feeds stdin straight to
        # serde_json::from_slice::<installer_bootc::BootcInstallInput>, so the
        # fields are flat. An envelope around them hides `subcommand` and the
        # helper refuses the request before any registry or signature work,
        # which is how ISO run 47174369835 installed nothing at all.
        template = re.search(r"operation=\$\(printf '(\{.*?\})'", self.text)
        self.assertIsNotNone(template, "guest no longer renders a printf JSON payload")
        payload = template.group(1) % ("docker://source", "target:stable", "/dev/vda")
        self.assertEqual(json.loads(payload)["subcommand"], "to-disk")
        self.assertEqual(
            set(json.loads(payload)),
            {
                "subcommand",
                "source_imgref",
                "target_imgref",
                "target",
                "wipe",
                "encryption",
                "skip_fetch_check",
                "skip_finalize",
                "root_subvolume",
                "tpm_recovery_ack",
            },
        )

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

    def test_every_path_ends_with_one_machine_readable_result(self):
        self.assertIn("ROWYN-SMOKE-RESULT ok", self.text)
        self.assertIn("ROWYN-SMOKE-RESULT failed", self.text)
        self.assertIn("exec >/dev/console 2>&1", self.text)


class NegativeGuestScriptTests(unittest.TestCase):
    def setUp(self):
        self.text = NEGATIVE_GUEST.read_text()

    def test_replaces_the_trusted_key_with_the_throwaway_fixture(self):
        self.assertIn("throwaway=/mnt/negative-update.pub", self.text)
        self.assertIn('install -m 0644 "$throwaway" "$update_key"', self.text)
        self.assertIn('cmp -s "$throwaway" "$update_key"', self.text)
        # Same path the policy names, different contents: the check changes
        # trust anchor, never the policy shape.
        self.assertIn("update_key=/usr/share/rowyn/update.pub", self.text)
        self.assertIn("grep -q 'update\\.pub' \"$policy\"", self.text)

    def test_drives_the_same_flat_helper_payload_as_the_positive_guest(self):
        self.assertIn('"$helper" --operation bootc-install', self.text)
        self.assertIn('"subcommand":"to-disk"', self.text)
        self.assertNotIn('"kind"', self.text)
        self.assertNotIn('"request"', self.text)
        self.assertNotIn("bootc install", self.text)

    def test_never_reports_an_install_as_expected(self):
        self.assertNotIn("ROWYN-SMOKE-RESULT ok", self.text)
        self.assertIn("install_succeeded_after_key_swap", self.text)
        self.assertIn("ROWYN-SMOKE-RESULT failed", self.text)


class NegativeKeyFixtureTests(unittest.TestCase):
    def test_is_a_public_key_that_is_not_the_update_key(self):
        text = NEGATIVE_KEY.read_text()
        self.assertTrue(text.startswith("-----BEGIN PUBLIC KEY-----"))
        self.assertTrue(text.rstrip().endswith("-----END PUBLIC KEY-----"))
        self.assertNotIn("PRIVATE", text)
        # A fixture equal to the shipped key would install normally and turn
        # the negative control into a no-op.
        self.assertNotEqual(text, UPDATE_KEY.read_text())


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

    def test_the_negative_control_is_dispatch_only_and_leaves_publishing_alone(self):
        proof = self.names.index("Prove the smoke test rejects a source without the update key")
        step = self.steps[proof]
        self.assertIn("github.event.inputs.negative_control == 'true'", step["if"])
        self.assertEqual(step["env"]["ROWYN_SMOKE_EXPECT"], "sigpolicy")
        self.assertEqual(step["env"]["ROWYN_SMOKE_GUEST"], "build/iso-smoke-guest-negative.sh")
        self.assertEqual(step["env"]["ROWYN_SMOKE_EVIDENCE"], "output/iso-smoke-negative")
        # It runs after the positive import and before anything is signed,
        # uploaded or published, which stays unconditional: the ISO is the
        # ordinary signed one, only the extra boot differs.
        self.assertGreater(proof, self.names.index(
            "Boot the installer ISO in QEMU and import the payload"))
        self.assertLess(proof, self.names.index("ISO summary, checksums, and signature"))
        sign = self.steps[self.names.index("ISO summary, checksums, and signature")]
        self.assertNotIn("if", sign)
        for name in ("Sign R2 copies of the ISO checksum", "Upload ISO to Cloudflare R2",
                     "Upload custom installer ISO"):
            self.assertNotIn("negative_control",
                             self.steps[self.names.index(name)].get("if", ""))
        dispatch = self.workflow[True]["workflow_dispatch"]["inputs"]["negative_control"]
        self.assertEqual(dispatch["type"], "boolean")
        self.assertIs(dispatch["default"], False)

    def test_smoke_evidence_uploads_without_gating_the_artifact(self):
        step = next(step for step in self.steps
                    if step.get("name") == "Upload ISO smoke evidence")
        self.assertIn("!cancelled()", step["if"])
        self.assertIn("output/iso-smoke/", step["with"]["path"])
        self.assertIn("output/iso-smoke-negative/", step["with"]["path"])
        self.assertEqual(step["with"]["if-no-files-found"], "warn")

    def test_iso_script_changes_trigger_the_iso_workflow(self):
        paths = self.workflow[True]["push"]["paths"]
        for entry in ("build/iso-smoke.sh", "build/iso-smoke-guest.sh",
                      "build/iso-smoke-guest-negative.sh", "build/tests/**"):
            self.assertIn(entry, paths)


if __name__ == "__main__":
    unittest.main()
