#!/usr/bin/env python3
"""The greeter configuration is image-owned and repaired before SDDM starts.

/etc survives an image update (bootc keeps local changes in its three-way
merge), so a drop-in edited on an installed machine shadows the image's copy
forever and the greeter can stay broken across every reboot. These tests pin
the repair path and its wiring; they do not start SDDM.
"""
from __future__ import annotations

import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "shared/rowyn-greeter-config"
DROP_IN = ROOT / "shared/rowyn-greeter-config.conf"
INSTALLED_DEFAULTS = ROOT / "shared/installed-desktop-defaults.sh"
CONTAINERFILE = ROOT / "Containerfile"
WORKFLOW = ROOT / ".github/workflows/build.yml"

IMAGE_COPY = (
    "[General]\n"
    "DisplayServer=wayland\n"
    "GreeterEnvironment=QT_IM_MODULE=qtvirtualkeyboard,QT_WAYLAND_SHELL_INTEGRATION=layer-shell\n"
    "\n"
    "[Wayland]\n"
    "CompositorCommand=kwin_wayland --drm --no-lockscreen --no-global-shortcuts --locale1\n"
)

STALE_HAND_EDIT = (
    "[General]\n"
    "DisplayServer=wayland\n"
    "InputMethod=qtvirtualkeyboard\n"
    "GreeterEnvironment=QT_IM_MODULE=qtvirtualkeyboard\n"
)


class GreeterConfigRepairTests(unittest.TestCase):
    def run_helper(self, source, target, main):
        environment = dict(
            os.environ,
            ROWYN_GREETER_CONFIG_SOURCE=str(source),
            ROWYN_GREETER_CONFIG_TARGET=str(target),
            ROWYN_GREETER_MAIN_CONFIG=str(main),
        )
        return subprocess.run(
            ["sh", str(HELPER)], text=True, capture_output=True, env=environment)

    def layout(self, root):
        source = root / "usr/share/rowyn/sddm/20-rowyn-desktop.conf"
        source.parent.mkdir(parents=True)
        source.write_text(IMAGE_COPY, encoding="utf-8")
        target = root / "etc/sddm.conf.d/20-rowyn-desktop.conf"
        target.parent.mkdir(parents=True)
        return source, target, root / "etc/sddm.conf"

    def test_stale_hand_edit_is_replaced_by_the_image_copy(self):
        with tempfile.TemporaryDirectory(prefix="rowyn-greeter-") as temp:
            root = Path(temp)
            source, target, main = self.layout(root)
            # The 2026-12-03 edit: Wayland pinned, no [Wayland] section, so
            # SDDM 0.21 falls back to weston, which the image does not install.
            target.write_text(STALE_HAND_EDIT, encoding="utf-8")

            result = self.run_helper(source, target, main)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), IMAGE_COPY)
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o644)
            self.assertIn("restored", result.stderr)
            self.assertFalse((target.parent / "20-rowyn-desktop.conf.rowyn-new").exists())

    def test_matching_copy_is_not_rewritten(self):
        with tempfile.TemporaryDirectory(prefix="rowyn-greeter-") as temp:
            root = Path(temp)
            source, target, main = self.layout(root)
            target.write_text(IMAGE_COPY, encoding="utf-8")
            before = target.stat().st_ino

            result = self.run_helper(source, target, main)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            self.assertEqual(target.stat().st_ino, before, "an identical file must not be replaced")
            self.assertEqual(target.read_text(encoding="utf-8"), IMAGE_COPY)

    def test_missing_image_copy_leaves_the_installed_file_alone(self):
        with tempfile.TemporaryDirectory(prefix="rowyn-greeter-") as temp:
            root = Path(temp)
            source, target, main = self.layout(root)
            source.unlink()
            target.write_text(STALE_HAND_EDIT, encoding="utf-8")

            result = self.run_helper(source, target, main)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), STALE_HAND_EDIT)
            self.assertIn("missing image copy", result.stderr)

    def test_main_config_pin_is_reported_and_left_unedited(self):
        with tempfile.TemporaryDirectory(prefix="rowyn-greeter-") as temp:
            root = Path(temp)
            source, target, main = self.layout(root)
            # /etc/sddm.conf outranks every drop-in; the helper must not edit a
            # file the image does not own, but must say why the fix cannot win.
            main.write_text("[General]\nDisplayServer=x11\n", encoding="utf-8")

            result = self.run_helper(source, target, main)

            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(main.read_text(encoding="utf-8"), "[General]\nDisplayServer=x11\n")
            self.assertIn("overrides", result.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), IMAGE_COPY)


class GreeterConfigWiringTests(unittest.TestCase):
    def test_drop_in_runs_the_repair_before_sddm_and_tolerates_failure(self):
        text = DROP_IN.read_text(encoding="utf-8")
        self.assertIn("ExecStartPre=-/usr/libexec/rowyn-greeter-config", text)

    def test_containerfile_installs_the_helper_and_the_drop_in(self):
        text = CONTAINERFILE.read_text(encoding="utf-8")
        self.assertIn(
            "/ctx/shared/rowyn-greeter-config /usr/libexec/rowyn-greeter-config", text)
        self.assertIn(
            "/usr/lib/systemd/system/sddm.service.d/50-rowyn-greeter-config.conf", text)
        # The image copy is written by the installed-desktop-defaults helper,
        # after the payload normalizer empties /var and before identity.
        self.assertLess(
            text.index("/ctx/shared/installed-desktop-defaults.sh"),
            text.index("install -Dm755 /ctx/shared/rowyn-greeter-config"))

    def test_image_smoke_checks_the_repair_path(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        for needle in (
            "/usr/share/rowyn/sddm/20-rowyn-desktop.conf",
            "/usr/libexec/rowyn-greeter-config",
            "/usr/lib/systemd/system/sddm.service.d/50-rowyn-greeter-config.conf",
            "ExecStartPre=-/usr/libexec/rowyn-greeter-config",
        ):
            self.assertIn(needle, text)

    def test_installed_defaults_ship_the_image_copy_and_the_etc_copy(self):
        with tempfile.TemporaryDirectory(prefix="rowyn-greeter-defaults-") as temp:
            root = Path(temp)
            result = subprocess.run(
                ["bash", str(INSTALLED_DEFAULTS), "--root", str(root)],
                text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)

            image = root / "usr/share/rowyn/sddm/20-rowyn-desktop.conf"
            installed = root / "etc/sddm.conf.d/20-rowyn-desktop.conf"
            self.assertTrue(image.is_file(), image)
            self.assertEqual(image.read_text(encoding="utf-8"),
                             installed.read_text(encoding="utf-8"))
            self.assertIn("[Wayland]", image.read_text(encoding="utf-8"))
            self.assertIn("CompositorCommand=kwin_wayland", image.read_text(encoding="utf-8"))
            self.assertEqual(stat.S_IMODE(image.stat().st_mode), 0o644)
            self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o644)


if __name__ == "__main__":
    unittest.main()
