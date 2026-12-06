from __future__ import annotations

import os
import importlib.util
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
PUBLISH = ROOT / "build/publish-disk-image.py"
spec = importlib.util.spec_from_file_location("publish_disk_image", PUBLISH)
if spec is None or spec.loader is None:
    raise RuntimeError("cannot load disk image publisher")
publish_disk_image = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish_disk_image)


class DiskImageSafetyTests(unittest.TestCase):
    def test_privileged_container_uses_private_staging_not_build_path(self):
        script = (ROOT / "build/disk-image.sh").read_text()
        self.assertIn('-v "$work:/data"', script)
        self.assertNotIn('-v "$PWD/build:/data"', script)
        self.assertIn("publish-disk-image.py", script)

    def test_existing_symlink_is_rejected_before_privileged_install(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            build = root / "build"
            fakebin = root / "fakebin"
            build.mkdir()
            fakebin.mkdir()
            target = root / "valuable-file"
            target.write_text("keep me")
            (build / "bootable.img").symlink_to(target)
            marker = root / "sudo-was-called"
            fake_sudo = fakebin / "sudo"
            fake_sudo.write_text("#!/bin/sh\nprintf called > \"$SUDO_MARKER\"\n")
            fake_sudo.chmod(0o755)
            script = build / "disk-image.sh"
            shutil.copy2(ROOT / "build/disk-image.sh", script)

            result = subprocess.run(
                ["/bin/bash", str(script)], text=True, capture_output=True,
                env=dict(os.environ, PATH=f"{fakebin}:/usr/bin:/bin",
                         SUDO_MARKER=str(marker)))

            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertFalse(marker.exists(), "must reject before sudo podman")
            self.assertEqual(target.read_text(), "keep me")

    def test_publication_replaces_a_raced_symlink_without_following_it(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_dir = root / "private-stage"
            build = root / "build"
            source_dir.mkdir()
            build.mkdir()
            image = source_dir / "bootable.img"
            image.write_bytes(b"disk image bytes")
            other = root / "important-file"
            other.write_bytes(b"preserve")
            (build / "bootable.img").symlink_to(other)

            publish_disk_image.publish(
                source_dir, build, os.getuid(), os.getgid())

            self.assertEqual(other.read_bytes(), b"preserve")
            self.assertFalse((build / "bootable.img").is_symlink())
            self.assertEqual((build / "bootable.img").read_bytes(), b"disk image bytes")

    def test_publisher_refuses_symlinked_output_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_dir = root / "private-stage"
            build = root / "build"
            source_dir.mkdir()
            build.mkdir()
            (source_dir / "bootable.img").write_bytes(b"disk image bytes")
            alias = root / "build-link"
            alias.symlink_to(build, target_is_directory=True)

            with self.assertRaises(OSError):
                publish_disk_image.publish(
                    source_dir, alias, os.getuid(), os.getgid())


if __name__ == "__main__":
    unittest.main()
