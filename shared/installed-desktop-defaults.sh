#!/usr/bin/env bash
# Install bounded first-boot policy for the installed KDE/SDDM payload.
#
# The payload is composed on a stateless /usr. Keep mutable overrides in /etc,
# mask only the confirmed Ubuntu Budgie cache units made unused by Breeze, and
# never make /usr writable.
set -euo pipefail

root=/
while (($#)); do
    case "$1" in
        --root)
            root=${2:?--root requires a path}
            shift 2
            ;;
        *)
            echo "usage: $0 [--root PATH]" >&2
            exit 2
            ;;
    esac
done

if [[ "$root" != / ]]; then
    root="${root%/}"
fi
root_path() {
    if [[ "$1" == /* ]]; then
        printf '%s%s' "$root" "$1"
    else
        printf '%s/%s' "$root" "$1"
    fi
}

# The package is selected explicitly in Containerfile. This drop-in overrides
# the vendor Budgie theme, QML import path, and display setup hook. The copy in
# /usr is the authority: bootc merges /etc three ways on an image update and
# keeps local edits, so a file edited on an installed machine shadows this one
# forever. sddm.service re-installs it over /etc before every greeter start
# (shared/rowyn-greeter-config). A deliberate local override belongs in a later
# drop-in such as /etc/sddm.conf.d/60-local.conf.
#
# InputMethod is set empty on purpose. SDDM's default is qtvirtualkeyboard,
# and forcing QT_IM_MODULE=qtvirtualkeyboard in GreeterEnvironment as well
# makes the greeter's on-screen keyboard open and lose focus in a loop: it
# flickers in front of the password field on a machine that has a physical
# keyboard. A device that needs the on-screen keyboard can put
# `InputMethod=qtvirtualkeyboard` (and the matching QT_IM_MODULE) in a later
# drop-in, where SDDM's per-key merge lets it win.
install -d "$(root_path /usr/share/rowyn/sddm)"
cat > "$(root_path /usr/share/rowyn/sddm/20-rowyn-desktop.conf)" <<'EOF'
[General]
DisplayServer=wayland
InputMethod=
GreeterEnvironment=QT_WAYLAND_SHELL_INTEGRATION=layer-shell

[Wayland]
CompositorCommand=kwin_wayland --drm --no-lockscreen --no-global-shortcuts --locale1

[Theme]
Current=breeze
ThemeDir=/usr/share/sddm/themes
CursorTheme=Breeze
EOF
chmod 0644 "$(root_path /usr/share/rowyn/sddm/20-rowyn-desktop.conf)"
install -d "$(root_path /etc/sddm.conf.d)"
install -m 0644 "$(root_path /usr/share/rowyn/sddm/20-rowyn-desktop.conf)" \
    "$(root_path /etc/sddm.conf.d/20-rowyn-desktop.conf)"
chmod 0644 "$(root_path /etc/sddm.conf.d/20-rowyn-desktop.conf)"

# Ubuntu's Budgie payload installs these three independent activation paths.
# Breeze does not consume the cache, and the updater writes both its cache and
# AccountsService QML under immutable /usr. Mask only these confirmed units.
for unit in \
    sddm-backgrounds-cache.service \
    sddm-backgrounds-cache.path \
    sddm-backgrounds-cache.timer; do
    vendor="$(root_path "/usr/lib/systemd/system/$unit")"
    # Breeze may prevent the optional Budgie theme package from being selected.
    # An absent updater needs no mask; present activation paths stay disabled.
    [[ -f "$vendor" ]] || continue
    target="$(root_path "/etc/systemd/system/$unit")"
    install -d "$(dirname "$target")"
    rm -f "$target"
    ln -s /dev/null "$target"
done

# Override the vendor basename in /etc so tmpfiles applies L!+ to an empty,
# regular, or stale resolver path after the stateless root has been mounted.
# The target remains on /run; systemd-resolved stays enabled by Containerfile.
install -d "$(root_path /etc/tmpfiles.d)"
cat > "$(root_path /etc/tmpfiles.d/systemd-resolve.conf)" <<'EOF'
# ! applies this at boot; + replaces a stale regular file captured by the image.
L!+ /etc/resolv.conf - - - - /run/systemd/resolve/stub-resolv.conf
EOF
chmod 0644 "$(root_path /etc/tmpfiles.d/systemd-resolve.conf)"
