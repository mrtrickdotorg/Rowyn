#!/bin/bash
# Rowyn installer smoke test — the half that runs as root inside the live ISO.
#
# build/iso-smoke.sh boots the ISO's own live system and starts this script
# through the kernel command line:
#
#   systemd.run="/bin/bash /mnt/iso-smoke-guest.sh /dev/vda"
#
# so it must stay self-contained and end every path with one machine-readable
# ROWYN-SMOKE-RESULT line on the serial console. It drives the shipped typed
# execution helper with the installation source the ISO itself carries, which
# is the operation the installer's Image phase performs — including the
# containers signature-policy check that an update-key mismatch fails. The
# command line is never rebuilt here: the helper owns the bootc argv.
set -uo pipefail

# Everything below is the CI log: systemd.run= output reaches the journal, but
# the serial console is what the harness reads, so write it there directly.
exec >/dev/console 2>&1

target="${1:-}"

if [ -z "$target" ]; then
    echo "ROWYN-SMOKE-RESULT failed missing_target_argument"
    exit 1
fi

fail() {
    printf 'ROWYN-SMOKE-RESULT failed %s\n' "$1"
    exit 1
}

env_file=/etc/rowyn-installer.env
policy=/etc/containers/policy.json
update_key=/usr/share/rowyn/update.pub
helper=/usr/bin/rowyn-installer-exec

[ -r "$env_file" ] || fail "missing_${env_file}"
# shellcheck source=/dev/null
. "$env_file"

[ -n "${ROWYN_SOURCE_IMAGE:-}" ] || fail empty_source_image
[ -n "${ROWYN_TARGET_IMAGE:-}" ] || fail empty_target_image
[[ "$ROWYN_SOURCE_IMAGE" =~ ^ghcr\.io/mrtrickdotorg/rowyn@sha256:[0-9a-f]{64}$ ]] \
    || fail "invalid_source_${ROWYN_SOURCE_IMAGE}"
[ -s "$update_key" ] || fail missing_update_key
[ -r "$policy" ] || fail missing_container_policy
# bootc enforces this policy while importing; an ISO whose policy no longer
# trusts the update key would accept an import nobody signs, so the smoke test
# refuses a policy that does not name the key it shipped.
grep -q 'update\.pub' "$policy" || fail policy_does_not_require_the_update_key
[ -x "$helper" ] || fail missing_installer_exec_helper
[ -b "$target" ] || fail "not_a_block_device_${target}"

printf 'ROWYN-SMOKE guest: source=%s target=%s disk=%s\n' \
    "$ROWYN_SOURCE_IMAGE" "$ROWYN_TARGET_IMAGE" "$target"

# The harness can ask for the boot half only: this proves the live system
# started under the firmware, the ISO's environment, policy and helper are
# present, and systemd.run= reached this script, without spending the install
# budget. It never touches the target disk.
if [ "${2:-}" = boot-only ]; then
    printf 'ROWYN-SMOKE-RESULT boot-ok source=%s\n' "$ROWYN_SOURCE_IMAGE"
    exit 0
fi

# The live boot starts this unit in parallel with NetworkManager, so wait for
# the registry instead of racing it, and fail loudly rather than hanging.
ready=0
for _ in $(seq 1 60); do
    if timeout 10 bash -c 'exec 3<>/dev/tcp/ghcr.io/443' 2>/dev/null; then
        ready=1
        break
    fi
    sleep 5
done
[ "$ready" -eq 1 ] || fail registry_unreachable

# BootcInstallInput, exactly as the daemon builds it for a whole-disk,
# plaintext, composefs install. wipe=true is safe here and only here: the disk
# is the disposable virtio image the harness created for this run.
operation=$(printf '{"kind":"bootc_install","request":{"subcommand":"to-disk","source_imgref":"docker://%s","target_imgref":"%s","target":"%s","wipe":true,"encryption":"none","skip_fetch_check":false,"skip_finalize":false,"root_subvolume":false,"tpm_recovery_ack":false}}' \
    "$ROWYN_SOURCE_IMAGE" "$ROWYN_TARGET_IMAGE" "$target")
printf '%s' "$operation" | "$helper" --operation bootc-install
status=$?

if [ "$status" -eq 0 ]; then
    printf 'ROWYN-SMOKE-RESULT ok source=%s\n' "$ROWYN_SOURCE_IMAGE"
else
    printf 'ROWYN-SMOKE-RESULT failed status=%s\n' "$status"
fi
exit "$status"
