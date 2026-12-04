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
# exited 0, i.e. bootc imported and installed the payload. With
# ROWYN_SMOKE_BOOT_ONLY=1 the run stops at the guest script's first line, which
# proves the firmware boot and the systemd.run= path in minutes.
#
# ROWYN_SMOKE_EXPECT=sigpolicy inverts the verdict for the negative control: the
# run passes only when the helper failed, the negative guest left its marker in
# the log and the console carries containers' signature rejection. Every other
# outcome - a boot timeout, an unreachable registry, an import that succeeded
# anyway - stays a failure.
#
# Conventions (OVMF paths, TCG when there is no /dev/kvm, serial log) follow
# build/run-vm.sh, which boots an already-built disk rather than an ISO.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

QEMU="${ROWYN_SMOKE_QEMU:-qemu-system-x86_64}"
XORRISO="${ROWYN_SMOKE_XORRISO:-xorriso}"
MKFS="${ROWYN_SMOKE_MKFS:-mkfs.ext4}"
SKOPEO="${ROWYN_SMOKE_SKOPEO:-skopeo}"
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
BOOT_ONLY="${ROWYN_SMOKE_BOOT_ONLY:-0}"
EXPECT="${ROWYN_SMOKE_EXPECT:-ok}"
GUEST_SCRIPT="${ROWYN_SMOKE_GUEST:-build/iso-smoke-guest.sh}"
NEGATIVE_KEY="${ROWYN_SMOKE_NEGATIVE_KEY:-build/tests/fixtures/negative-update.pub}"
SIGPOLICY_PATTERN='None of the signatures were accepted|signature verification failed|invalid signature when validating ASN\.1'
OVMF_CODE="${OVMF_CODE:-/usr/share/OVMF/OVMF_CODE_4M.fd}"
OVMF_VARS="${OVMF_VARS:-/usr/share/OVMF/OVMF_VARS_4M.fd}"

iso="${1:-}"
if [ -z "$iso" ]; then
    mapfile -t found < <(find output -maxdepth 1 -type f -name 'rowyn-custom-installer-*.iso' -print 2>/dev/null | sort)
    (( ${#found[@]} == 1 )) || {
        echo "usage: $0 [ISO]   (default: the single output/rowyn-custom-installer-*.iso)" >&2
        exit 2
    }
    iso="${found[0]}"
fi
[ -f "$iso" ] || { echo "no such ISO: $iso" >&2; exit 2; }
[ -r "$OVMF_CODE" ] || { echo "OVMF firmware missing: $OVMF_CODE (apt install ovmf)" >&2; exit 2; }
[ -r "$OVMF_VARS" ] || { echo "OVMF vars missing: $OVMF_VARS (apt install ovmf)" >&2; exit 2; }
for tool in "$QEMU" "$XORRISO" "$MKFS"; do
    command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
done
case "$EXPECT" in
    ok|sigpolicy) ;;
    *) echo "ROWYN_SMOKE_EXPECT must be ok or sigpolicy, not '$EXPECT'" >&2; exit 2 ;;
esac
[ -r "$GUEST_SCRIPT" ] || { echo "missing guest script: $GUEST_SCRIPT" >&2; exit 2; }
if [ "$EXPECT" = sigpolicy ] && [ ! -s "$NEGATIVE_KEY" ]; then
    echo "missing throwaway update key: $NEGATIVE_KEY" >&2
    exit 2
fi

work="${ROWYN_SMOKE_WORKDIR:-$(mktemp -d "${TMPDIR:-/tmp}/rowyn-iso-smoke.XXXXXX")}"
mkdir -p "$work"
serial="$work/serial.log"
qemu_pid=""

source_digest=""
revision="unknown"

# What this ISO installs, as opposed to what it is named for: the payload
# digest's own org.opencontainers.image.revision label. The ISO is named and
# signed for the commit in its filename, so when the two disagree the install
# ships a different commit than the one that was verified (ISO 47254278906 was
# named 8b189196 and installed 3025126). The workflow now refuses that pair at
# dispatch; the report records the digest's revision so the artifact says what
# an existing ISO actually installs.
payload_provenance() {
    local metadata="${iso%.iso}.json" raw=""
    [ -r "$metadata" ] || return 0
    source_digest="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1])).get("source_digest") or "")' "$metadata" 2>/dev/null || true)"
    [[ "$source_digest" =~ ^sha256:[0-9a-f]{64}$ ]] || { source_digest=""; return 0; }
    command -v "$SKOPEO" >/dev/null || return 0
    raw="$("$SKOPEO" inspect --no-creds "docker://ghcr.io/mrtrickdotorg/rowyn@${source_digest}" 2>/dev/null || true)"
    [ -n "$raw" ] || return 0
    revision="$(python3 -c 'import json, sys; print((json.load(sys.stdin).get("Labels") or {}).get("org.opencontainers.image.revision") or "unknown")' <<< "$raw" 2>/dev/null || true)"
    [ -n "$revision" ] || revision="unknown"
}

# One durable answer for whoever reads the artifact; the console says the same
# thing as it happens.
report() {
    {
        echo "verdict=$1"
        echo "iso=$iso"
        echo "source_digest=${source_digest:-unknown}"
        echo "revision=$revision"
        sha256sum "$iso" 2>/dev/null || true
    } > "$work/iso-smoke-report.txt"
}

stop_qemu() {
    [ -n "$qemu_pid" ] || return 0
    kill "$qemu_pid" 2>/dev/null || true
    wait "$qemu_pid" 2>/dev/null || true
    qemu_pid=""
}

cleanup() {
    local status=$?
    stop_qemu
    if [ -n "$EVIDENCE" ]; then
        mkdir -p "$EVIDENCE"
        cp -f "$work"/{iso-smoke-report.txt,serial.log,cmdline} "$EVIDENCE"/ 2>/dev/null || true
    fi
    if [ "$KEEP" = 1 ]; then
        echo "[iso-smoke] kept work directory: $work" >&2
    else
        rm -rf "$work"
    fi
    return "$status"
}
trap cleanup EXIT

echo "[iso-smoke] ISO: $iso"
payload_provenance
echo "[iso-smoke] installing revision: $revision (payload ${source_digest:-unknown})"
echo "[iso-smoke] work: $work"

# The ISO's own live media, not a rebuilt root: casper needs the kernel, the
# initrd and the squashfs from the file this run is gating.
"$XORRISO" -osirrox on -overwrite on -indev "$iso" \
    -extract /casper/vmlinuz "$work/vmlinuz" \
    -extract /casper/initrd "$work/initrd" >/dev/null
test -s "$work/vmlinuz" && test -s "$work/initrd"

# Target disk: a file created here, never a host device.
truncate -s "${DISK_GIB}G" "$work/disk.img"

# Script delivery: a tiny read-only ext4 image the guest mounts by label. No
# file is added to the ISO, and nothing is typed into a shell in the guest.
mkdir -p "$work/smoke-fs"
install -m 0755 "$GUEST_SCRIPT" "$work/smoke-fs/iso-smoke-guest.sh"
if [ "$EXPECT" = sigpolicy ]; then
    # The negative guest swaps this over /usr/share/rowyn/update.pub inside the
    # live system; it never travels in the ISO, so the ISO stays the real one.
    install -m 0644 "$NEGATIVE_KEY" "$work/smoke-fs/negative-update.pub"
fi
truncate -s 16M "$work/smoke.img"
"$MKFS" -q -F -L ROWYN_SMOKE -d "$work/smoke-fs" "$work/smoke.img"

cp "$OVMF_VARS" "$work/ovmf-vars.fd"

accel="tcg,thread=multi"
if [ -r /dev/kvm ] && [ -w /dev/kvm ]; then
    accel="kvm"
fi

# boot=casper + live-media-path are the ISO's own GRUB entry; the rest makes
# the run unattended: multi-user.target skips the desktop, the two systemd.run
# commands mount the smoke media and start the guest script in order, and the
# run unit's exit actions shut the VM down when it finishes. systemd.wants= is
# needed because an explicit systemd.unit= leaves that generated unit out of
# the default target's wants.
append="boot=casper live-media-path=/casper username=liveuser hostname=rowyn-live"
append+=" console=ttyS0,115200n8 systemd.journald.forward_to_console=1"
append+=" systemd.unit=multi-user.target random.trust_cpu=on"
append+=" systemd.run=\"/bin/mount -o ro LABEL=ROWYN_SMOKE /mnt\""
append+=" systemd.run=\"/bin/bash /mnt/iso-smoke-guest.sh /dev/vda\""
append+=" systemd.wants=kernel-command-line.service"
append+=" systemd.run_success_action=poweroff systemd.run_failure_action=poweroff"
printf '%s\n' "$append" > "$work/cmdline"

echo "[iso-smoke] starting QEMU (accel=${accel%%,*}, ${CPUS} cpus, ${RAM_MB} MiB)"
"$QEMU" \
    -machine q35 -accel "$accel" \
    -cpu max -smp "$CPUS" -m "$RAM_MB" \
    -drive if=pflash,format=raw,unit=0,readonly=on,file="$OVMF_CODE" \
    -drive if=pflash,format=raw,unit=1,file="$work/ovmf-vars.fd" \
    -kernel "$work/vmlinuz" -initrd "$work/initrd" -append "$append" \
    -drive file="$work/disk.img",format=raw,if=virtio \
    -drive file="$work/smoke.img",format=raw,if=virtio,readonly=on \
    -drive file="$iso",media=cdrom,readonly=on \
    -netdev user,id=net0 -device virtio-net-pci,netdev=net0 \
    -display none -serial "file:$serial" -monitor none -no-reboot &
qemu_pid=$!

verdict="timeout"
started=$SECONDS
while :; do
    if grep -aq 'ROWYN-SMOKE-RESULT ok' "$serial" 2>/dev/null; then
        verdict="ok"
        break
    fi
    if grep -aq 'ROWYN-SMOKE-RESULT failed' "$serial" 2>/dev/null; then
        verdict="failed"
        break
    fi
    # The guest keeps going into the install after this line; the disposable
    # VM is simply stopped here.
    if [ "$BOOT_ONLY" = 1 ] && grep -aq 'ROWYN-SMOKE guest:' "$serial" 2>/dev/null; then
        verdict="boot-ok"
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

stop_qemu

# The negative run inverts the verdict, but only on the evidence it is asking
# for: the negative guest spoke, the helper failed, and the console carries the
# containers signature rejection. A bare non-zero exit is not enough, because a
# boot timeout or an unreachable registry would look the same.
if [ "$EXPECT" = sigpolicy ] \
   && [ "$verdict" = failed ] \
   && grep -aq 'ROWYN-SMOKE negative:' "$serial" 2>/dev/null \
   && grep -aqE "$SIGPOLICY_PATTERN" "$serial" 2>/dev/null; then
    verdict="rejected"
fi

report "$verdict"

success=0
if [ "$verdict" = rejected ]; then
    success=1
elif [ "$EXPECT" = ok ] && { [ "$verdict" = ok ] || [ "$verdict" = boot-ok ]; }; then
    success=1
fi

if [ "$success" = 1 ]; then
    case "$verdict" in
        rejected)
            echo "[iso-smoke] the containers signature policy refused the install, as the negative control requires:"
            ;;
        ok)
            echo "[iso-smoke] the installer imported and installed the payload:"
            ;;
        *)
            echo "[iso-smoke] the live system booted and reached the smoke script (no install was run):"
            ;;
    esac
    grep -a 'ROWYN-SMOKE' "$serial" | tail -n 3
    exit 0
fi

if [ "$EXPECT" = sigpolicy ] && [ "$verdict" = ok ]; then
    echo "::error::The negative control is broken: the install succeeded after the ISO's trusted update key was replaced, so the signature policy is not what refuses an untrusted source." >&2
fi

echo "[iso-smoke] the install did not complete (${verdict}); last serial output:" >&2
if [ -f "$serial" ]; then
    tail -n 200 "$serial" >&2
else
    echo "[iso-smoke] no serial log was produced; QEMU did not start" >&2
fi

if [ "$EXPECT" = sigpolicy ] && [ "$verdict" = failed ]; then
    echo "::error::The install failed, but not with the containers signature-policy rejection the negative control requires; see the serial output above." >&2
fi

if [ "$EXPECT" = ok ] && grep -aqE "$SIGPOLICY_PATTERN" "$serial" 2>/dev/null; then
    echo "::error::The ISO's installation source fails the live signature policy (see the serial output above): bootc enforces /etc/containers/policy.json, which trusts keys/update.pub, and the digest this ISO installs is not signed with that key. Check the promote job's install-source signing step and configure-live.sh's build-time check." >&2
fi

if [ "$verdict" = boot-timeout ]; then
    echo "[iso-smoke] the live system never reached the smoke script within ${BOOT_TIMEOUT}s: check the kernel/initrd extraction, the OVMF firmware and the systemd.run= command line (recorded in cmdline)" >&2
fi

if [ "$verdict" = timeout ]; then
    echo "[iso-smoke] timed out after ${TIMEOUT}s without a ROWYN-SMOKE-RESULT line" >&2
fi

exit 1
