#!/usr/bin/env bash
# Create a bootable disk image from a built Rowyn container image.
# Mirrors Bootcrew's `just disk-image`: runs the image privileged and lets
# bootc install itself onto a loopback file with the composefs backend.
set -euo pipefail

IMAGE="${1:-rowyn:spike}"
repo_root="$(cd "$(dirname "$0")/.." && pwd -P)"
cd "$repo_root"
if [ "$EUID" -eq 0 ]; then
    echo "run this script as an unprivileged user; it invokes sudo where needed" >&2
    exit 1
fi

if [ -L build/bootable.img ]; then
    echo "refusing symlinked disk image path: build/bootable.img" >&2
    exit 1
fi
if [ -e build/bootable.img ] && [ ! -f build/bootable.img ]; then
    echo "refusing non-regular disk image path: build/bootable.img" >&2
    exit 1
fi

# Run bootc against a root-owned scratch directory outside the user-writable
# build tree. The privileged container must never open the output pathname.
secure_parent="$repo_root/build"
while [ -w "$secure_parent" ]; do
    parent="$(dirname "$secure_parent")"
    [ "$parent" != "$secure_parent" ] || {
        echo "cannot find a non-user-writable staging parent" >&2
        exit 1
    }
    secure_parent="$parent"
done
target_device="$(stat -c '%d' "$repo_root/build")"
stage_device="$(stat -c '%d' "$secure_parent")"
[ "$target_device" = "$stage_device" ] || {
    echo "secure staging parent is not on the build filesystem" >&2
    exit 1
}
work="$(sudo mktemp -d "$secure_parent/.rowyn-disk-image.XXXXXX")"
trap 'sudo rm -rf -- "$work"' EXIT
sudo fallocate -l 20G "$work/bootable.img"

sudo podman run \
    --rm --privileged --pid=host \
    -v /var/lib/containers:/var/lib/containers \
    -v /etc/containers:/etc/containers \
    -v /dev:/dev \
    -v "$work:/data" \
    "$IMAGE" bootc install to-disk \
        --composefs-backend \
        --via-loopback /data/bootable.img \
        --filesystem ext4 \
        --wipe \
        --bootloader systemd

sudo python3 "$repo_root/build/publish-disk-image.py" \
    "$work" "$repo_root/build" "$(id -u)" "$(id -g)"

echo "disk image ready: build/bootable.img (from $IMAGE)"
