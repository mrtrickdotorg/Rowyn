#!/bin/bash
# Rowyn installer smoke test — the negative half that runs as root inside the
# live ISO.
#
# build/iso-smoke.sh boots the ISO a second time with this script instead of
# build/iso-smoke-guest.sh when ROWYN_SMOKE_EXPECT=sigpolicy. It does what the
# positive guest does — drive the shipped helper with the ISO's own source —
# after replacing /usr/share/rowyn/update.pub with the throwaway key the smoke
# media carries. The policy still demands a signature by that path, so the
# helper must fail in the containers signature check; an install that succeeds
# means the policy is not what refuses an untrusted source.
#
# This script always exits non-zero: the harness, not the guest, decides that
# the failure is the one it asked for. Every path ends with one machine-readable
# ROWYN-SMOKE-RESULT line on the serial console.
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
throwaway=/mnt/negative-update.pub

[ -r "$env_file" ] || fail "missing_${env_file}"
# shellcheck source=/dev/null
. "$env_file"

[ -n "${ROWYN_SOURCE_IMAGE:-}" ] || fail empty_source_image
[ -n "${ROWYN_TARGET_IMAGE:-}" ] || fail empty_target_image
[[ "$ROWYN_SOURCE_IMAGE" =~ ^ghcr\.io/mrtrickdotorg/rowyn@sha256:[0-9a-f]{64}$ ]] \
    || fail "invalid_source_${ROWYN_SOURCE_IMAGE}"
[ -s "$update_key" ] || fail missing_update_key
[ -r "$policy" ] || fail missing_container_policy
grep -q 'update\.pub' "$policy" || fail policy_does_not_require_the_update_key
[ -x "$helper" ] || fail missing_installer_exec_helper
[ -b "$target" ] || fail "not_a_block_device_${target}"
[ -s "$throwaway" ] || fail missing_negative_update_key

# The control only means something if trust actually changes: a fixture equal to
# the shipped key would let the install succeed, and the harness reads a
# successful install as a broken negative control.
cmp -s "$throwaway" "$update_key" && fail negative_key_matches_shipped_key

printf 'ROWYN-SMOKE negative: source=%s target=%s disk=%s\n' \
    "$ROWYN_SOURCE_IMAGE" "$ROWYN_TARGET_IMAGE" "$target"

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

# Replace the key the policy names, then prove the file bootc will read is the
# throwaway one. The policy keeps the same keyPath, so nothing about the check
# except the trust anchor changes.
install -m 0644 "$throwaway" "$update_key" || fail cannot_replace_update_key
cmp -s "$throwaway" "$update_key" || fail update_key_not_replaced
printf 'ROWYN-SMOKE negative: %s now carries a throwaway key; the install must fail the signature policy\n' \
    "$update_key"

# Same flat BootcInstallInput as the positive guest: `--operation bootc-install`
# feeds stdin straight to installer_bootc::BootcInstallInput, so the fields sit
# at the top level.
operation=$(printf '{"subcommand":"to-disk","source_imgref":"docker://%s","target_imgref":"%s","target":"%s","wipe":true,"encryption":"none","skip_fetch_check":false,"skip_finalize":false,"root_subvolume":false,"tpm_recovery_ack":false}' \
    "$ROWYN_SOURCE_IMAGE" "$ROWYN_TARGET_IMAGE" "$target")
printf '%s' "$operation" | "$helper" --operation bootc-install
status=$?

if [ "$status" -eq 0 ]; then
    # Never report this as the expected rejection: the trust anchor did not
    # matter, which is exactly the regression the negative control exists for.
    printf 'ROWYN-SMOKE-RESULT failed install_succeeded_after_key_swap\n'
    exit 1
fi

printf 'ROWYN-SMOKE-RESULT failed status=%s\n' "$status"
exit 1
