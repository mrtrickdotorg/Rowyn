#!/usr/bin/env bash
# Boot an installer ISO in QEMU and run a real installation import.
#
# The point is narrow and deliberate: the ISO installs the exact digest in
# /etc/rowyn-installer.env, bootc enforces that live system's containers
# signature policy, and that policy trusts only keys/update.pub. When promote
# stops signing the installation source (3025126), the import fails with "None
# of the signatures were accepted" — at a user's install. This harness makes
# that failure happen here instead.
#
# What it does: boots the ISO's own live system under OVMF (its kernel, initrd
# and casper squashfs; the harness supplies the kernel command line, so GRUB's
# menu is not exercised), then runs the shipped rowyn-installer-exec with the
# bootc_install operation against a scratch virtio disk. Pass means the helper
# exited 0, i.e. bootc imported and installed the payload.
#
# Conventions (OVMF paths, TCG when there is no /dev/kvm, serial log) follow
# build/run-vm.sh, which boots an already-built disk rather than an ISO.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

QEMU="${ROWYN_SMOKE_QEMU:-qemu-system-x86_64}"
XORRISO="${ROWYN_SMOKE_XORRISO:-xorriso}"
MKFS="${ROWYN_SMOKE_MKFS:-mkfs.ext4}"
TIMEOUT="${ROWYN_SMOKE_TIMEOUT:-7200}"
# The guest script's first line proves the live system booted and systemd.run=
# reached it. Without one, an unbootable VM must not consume the install
# budget before saying so.
BOOT_TIMEOUT="${ROWYN_SMOKE_BOOT_TIMEOUT:-1800}"
POLL="${ROWYN_SMOKE_POLL:-10}"
RAM_MB="${ROWYN_SMOKE_RAM_MB:-8192}"
CPUS="${ROWYN_SMOKE_CPUS:-4}"
DISK_GIB="${ROWYN_SMOKE_DISK_GIB:-32}"
KEEP="${ROWYN_SMOKE_KEEP:-0}"
EVIDENCE="${ROWYN_SMOKE_EVIDENCE:-}"
# 1 = stop once the live system has reached the guest script. It checks the
# firmware boot, the ISO's kernel/initrd/squashfs and the systemd.run= path in
# minutes instead of bypassing them, without starting an install.
BOOT_ONLY="${ROWYN_SMOKE_BOOT_ONLY:-0}"
OVMF_CODE="${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}"
OVMF_VARS="${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}"

usage() {
    echo "usage: $0 [ISO]   (default: the single output/rowyn-custom-installer-*.iso)" >&2
    exit 2
}

iso="${1:-${ROWYN_SMOKE_ISO:-}}"
if [ -z "$iso" ]; then
    mapfile -t found < <(find output -maxdepth 1 -type f -name 'rowyn-custom-installer-*.iso' -print 2>/dev/null | sort)
    (( ${#found[@]} == 1 )) || usage
    iso="${found[0]}"
fi
[ -f "$iso" ] || { echo "no such ISO: $iso" >&2; exit 2; }
[ -r "$OVMF_CODE" ] || { echo "OVMF firmware missing: $OVMF_CODE (apt install ovmf)" >&2; exit 2; }
[ -r "$OVMF_VARS" ] || { echo "OVMF vars missing: $OVMF_VARS (apt install ovmf)" >&2; exit 2; }
command -v "$QEMU" >/dev/null || { echo "qemu missing: $QEMU" >&2; exit 2; }
command -v "$XORRISO" >/dev/null || { echo "xorriso missing: $XORRISO" >&2; exit 2; }
command -v "$MKFS" >/dev/null || { echo "mkfs.ext4 missing: $MKFS" >&2; exit 2; }

work="${ROWYN_SMOKE_WORKDIR:-$(mktemp -d "${TMPDIR:-/tmp}/rowyn-iso-smoke.XXXXXX")}"
mkdir -p "$work"
qemu_pid=""

report() {
    local verdict="$1" digest=""
    local sidecar="${iso%.iso}.json"
    if [ -f "$sidecar" ]; then
        digest="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1])).get("source_digest", ""))' "$sidecar" 2>/dev/null || true)"
    fi
    {
        echo "verdict=${verdict}"
        echo "iso=${iso}"
        echo "source_digest=${digest}"
        sha256sum "$iso" 2>/dev/null || true
    } | tee "$work/iso-smoke-report.txt"
}

copy_evidence() {
    [ -n "$EVIDENCE" ] || return 0
    mkdir -p "$EVIDENCE"
    cp -f "$work/iso-smoke-report.txt" "$EVIDENCE/" 2>/dev/null || true
    cp -f "$work/serial.log" "$EVIDENCE/" 2>/dev/null || true
    cp -f "$work/cmdline" "$EVIDENCE/" 2>/dev/null || true
}

cleanup() {
    local status=$?
    if [ -n "$qemu_pid" ] && kill -0 "$qemu_pid" 2>/dev/null; then
        kill "$qemu_pid" 2>/dev/null || true
        wait "$qemu_pid" 2>/dev/null || true
    fi
    copy_evidence
    if [ "$KEEP" != 1 ]; then
        rm -rf "$work"
    else
        echo "[iso-smoke] kept work directory: $work" >&2
    fi
    return "$status"
}
trap cleanup EXIT

echo "[iso-smoke] ISO: $iso"
echo "[iso-smoke] work: $work"

# The ISO's own live media, not a rebuilt root: casper needs the kernel, the
# initrd and the squashfs from the file this run is gating.
"$XORRISO" -osirrox on -overwrite on -indev "$iso" \
    -extract /casper/vmlinuz "$work/vmlinuz" \
    -extract /casper/initrd "$work/initrd" >/dev/null
chmod u+w "$work/vmlinuz" "$work/initrd"
test -s "$work/vmlinuz" && test -s "$work/initrd"

# Target disk: a file created here, never a host device. Refuse anything else
# so a mis-set variable cannot wipe the runner.
target_disk="$work/disk.img"
truncate -s "${DISK_GIB}G" "$target_disk"
[ -f "$target_disk" ] || { echo "target disk is not a regular file" >&2; exit 2; }

# Script delivery: a tiny read-only ext4 image the guest mounts by label. No
# file is added to the ISO, and nothing is typed into a shell in the guest.
smoke_fs="$work/smoke-fs"
mkdir -p "$smoke_fs"
install -m 0755 build/iso-smoke-guest.sh "$smoke_fs/iso-smoke-guest.sh"
truncate -s 16M "$work/smoke.img"
"$MKFS" -q -F -L ROWYN_SMOKE -d "$smoke_fs" "$work/smoke.img"

cp "$OVMF_VARS" "$work/ovmf-vars.fd"

accel="tcg,thread=multi"
if [ -r /dev/kvm ] && [ -w /dev/kvm ]; then
    accel="kvm"
fi

# boot=casper + live-media-path are the ISO's own GRUB entry; the rest makes
# the run unattended: multi-user.target skips the desktop, the two systemd.run
# commands mount the smoke media and start the guest script in order, and the
# default exit actions shut the VM down when it finishes.
append="boot=casper live-media-path=/casper username=liveuser hostname=rowyn-live"
append+=" console=ttyS0,115200n8 systemd.journald.forward_to_console=1"
append+=" systemd.unit=multi-user.target"
append+=" random.trust_cpu=on"
append+=" systemd.run=\"/bin/mount -o ro LABEL=ROWYN_SMOKE /mnt\""
guest_command="/bin/bash /mnt/iso-smoke-guest.sh /dev/vda"
if [ "$BOOT_ONLY" = 1 ]; then
    guest_command+=" boot-only"
fi
append+=" systemd.run=\"${guest_command}\""
# An explicit systemd.unit= skips the desktop but also leaves the generated
# run unit out of the default target's wants, so ask for it by name.
append+=" systemd.wants=kernel-command-line.service"
append+=" systemd.run_success_action=poweroff systemd.run_failure_action=poweroff"
printf '%s\n' "$append" > "$work/cmdline"

echo "[iso-smoke] starting QEMU (accel=${accel%%[,}], ${CPUS} cpus, ${RAM_MB} MiB)"
"$QEMU" \
    -machine q35 -accel "$accel" \
    -cpu max -smp "$CPUS" -m "$RAM_MB" \
    -drive if=pflash,format=raw,unit=0,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,unit=1,file="$work/ovmf-vars.fd" \
    -kernel "$work/vmlinuz" -initrd "$work/initrd" -append "$append" \
    -drive file="$target_disk",format=raw,if=virtio \
    -drive file="$work/smoke.img",format=raw,if=virtio,readonly=on \
    -drive file="$iso",media=cdrom,readonly=on \
    -netdev user,id=net0 -device virtio-net-pci,netdev=net0 \
    -display none -serial "file:$work/serial.log" -monitor none -no-reboot &
qemu_pid=$!

serial="$work/serial.log"
verdict="timeout"
started=$SECONDS
while :; do
    if grep -aq 'ROWYN-SMOKE-RESULT boot-ok' "$serial" 2>/dev/null; then
        verdict="boot-ok"
        break
    fi
    if grep -aq 'ROWYN-SMOKE-RESULT ok' "$serial" 2>/dev/null; then
        verdict="ok"
        break
    fi
    if grep -aq 'ROWYN-SMOKE-RESULT failed' "$serial" 2>/dev/null; then
        verdict="failed"
        break
    fi
    if ! kill -0 "$qemu_pid" 2>/dev/null; then
        verdict="vm-exited"
        break
    fi
    if (( SECONDS - started >= BOOT_TIMEOUT )) && ! grep -aq 'ROWYN-SMOKE' "$serial" 2>/dev/null; then
        verdict="boot-timeout"
        break
    fi
    if (( SECONDS - started >= TIMEOUT )); then
        verdict="timeout"
        break
    fi
    sleep "$POLL"
done

kill "$qemu_pid" 2>/dev/null || true
wait "$qemu_pid" 2>/dev/null || true
qemu_pid=""

if [ ! -f "$serial" ]; then
    echo "[iso-smoke] no serial log was produced; QEMU did not start" >&2
    report "vm-exited"
    exit 1
fi

if [ "$verdict" = boot-ok ]; then
    echo "[iso-smoke] the live system booted and reached the smoke script (no install was run):"
    grep -a 'ROWYN-SMOKE' "$serial" | tail -n 5
    report "boot-ok" >/dev/null
    exit 0
fi

if [ "$verdict" = ok ]; then
    echo "[iso-smoke] the installer imported and installed the payload:"
    grep -a 'ROWYN-SMOKE' "$serial" | tail -n 3
    report "ok" >/dev/null
    exit 0
fi

echo "[iso-smoke] the install did not complete (${verdict}); last serial output:" >&2
tail -n 200 "$serial" >&2
report "$verdict" >/dev/null

if grep -aqE 'None of the signatures were accepted|signature verification failed|invalid signature when validating ASN\.1' "$serial"; then
    echo "::error::The ISO's installation source fails the live signature policy (see the serial output above): bootc enforces /etc/containers/policy.json, which trusts keys/update.pub, and the digest this ISO installs is not signed with that key. Check the promote job's install-source signing step and configure-live.sh's build-time check." >&2
fi

if [ "$verdict" = boot-timeout ]; then
    echo "[iso-smoke] the live system never reached the smoke script within ${BOOT_TIMEOUT}s: check the kernel/initrd extraction, the OVMF firmware and the systemd.run= command line (recorded in cmdline)" >&2
fi

if [ "$verdict" = timeout ]; then
    echo "[iso-smoke] timed out after ${TIMEOUT}s without a ROWYN-SMOKE-RESULT line" >&2
fi

exit 1
