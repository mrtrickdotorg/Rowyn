#!/usr/bin/env bash
# Boot the Rowyn disk image in QEMU for gate testing.
# Requires: qemu-system-x86_64 and OVMF UEFI firmware (apt: ovmf).
# No /dev/kvm on the build VM -> TCG emulation (slow but valid).
# The payload ships no login user (the spike account was removed), so this
# disk image boots to a login screen with no account to enter: use it for
# boot/serial observation only. Interactive gate tests go through the
# installer ISO, which creates the system's only account.
# Each run gets its own directory under build/run-<timestamp>-<pid>/ holding
# its writable UEFI vars, serial console log and pidfile, so concurrent
# launches (or a relaunch while an old guest is still up) do not share state.
# Kill with: pkill -f bootable.img
set -euo pipefail

cd "$(dirname "$0")/.."

OVMF_CODE="${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}"
OVMF_VARS="${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}"
[ -f "$OVMF_CODE" ] || { echo "OVMF firmware missing: $OVMF_CODE (apt install ovmf)" >&2; exit 1; }

RUN_DIR="build/run-$(date +%Y%m%d-%H%M%S)-$$"
mkdir -p "$RUN_DIR"

# Per-boot writable copy of the UEFI vars
cp "$OVMF_VARS" "$RUN_DIR/ovmf-vars.fd"

exec qemu-system-x86_64 \
    -machine q35 -accel tcg \
    -cpu max -smp 2 -m 4096 \
    -drive if=pflash,format=raw,unit=0,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,unit=1,file="$RUN_DIR/ovmf-vars.fd" \
    -drive file=build/bootable.img,format=raw,if=virtio \
    -netdev user,id=net0,hostfwd=tcp::2222-:22 \
    -device virtio-net-pci,netdev=net0 \
    -display none -serial file:"$RUN_DIR/serial.log" -monitor none \
    -pidfile "$RUN_DIR/qemu.pid" -daemonize

echo "VM started (pid $(cat "$RUN_DIR/qemu.pid")); serial log: $RUN_DIR/serial.log"
