#!/usr/bin/env python3
"""Atomically publish a staged disk image without following output symlinks."""
from __future__ import annotations

import os
from pathlib import Path
import stat
import sys


def open_directory(path: str | Path) -> int:
    """Walk an absolute directory path using no-follow dirfd lookups."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("directory path must be absolute and normalized")
    fd = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        for component in path.parts[1:]:
            next_fd = os.open(
                component,
                os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                dir_fd=fd,
            )
            os.close(fd)
            fd = next_fd
        return fd
    except BaseException:
        os.close(fd)
        raise


def publish(source_dir: str | Path, target_dir: str | Path,
            owner_uid: int, owner_gid: int) -> None:
    """Atomically rename the staged image into target_dir, never following links."""
    source_fd = open_directory(source_dir)
    target_fd = open_directory(target_dir)
    try:
        source_dir_stat = os.fstat(source_fd)
        target_dir_stat = os.fstat(target_fd)
        if source_dir_stat.st_dev != target_dir_stat.st_dev:
            raise ValueError("staging and output directories must share a filesystem")
        if target_dir_stat.st_uid != owner_uid or not target_dir_stat.st_mode & 0o200:
            raise ValueError("output directory must be owned and writable by the caller")

        image_fd = os.open(
            "bootable.img", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=source_fd)
        try:
            image_stat = os.fstat(image_fd)
            if not stat.S_ISREG(image_stat.st_mode):
                raise ValueError("staged disk image is not a regular file")
            os.fchown(image_fd, owner_uid, owner_gid)
            os.fchmod(image_fd, 0o644)
            os.fsync(image_fd)
        finally:
            os.close(image_fd)

        # renameat replaces a destination symlink itself rather than following
        # its referent. Both directory descriptors pin the validated directories.
        os.replace(
            "bootable.img", "bootable.img",
            src_dir_fd=source_fd, dst_dir_fd=target_fd)
        os.fsync(target_fd)
    finally:
        os.close(target_fd)
        os.close(source_fd)


def main() -> int:
    if len(sys.argv) != 5:
        print("usage: publish-disk-image.py STAGE_DIR OUTPUT_DIR UID GID", file=sys.stderr)
        return 2
    try:
        publish(sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    except (OSError, ValueError) as error:
        print(f"publish-disk-image: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
