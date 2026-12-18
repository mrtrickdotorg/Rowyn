# Known issues and qualification status

One place for everything Rowyn does not yet claim. If a limitation
is not listed here or in the doc it links to, assume it is a bug and
report it — see [Support](support.md).

## Installation

- **Install alongside Windows (`resize_ntfs`) is experimental.** It
  is offered by the installer but not yet qualified end-to-end
  against a real Windows installation (shrink → install → dual-boot
  → update → rollback). Source tests cover its gates; the QEMU
  smoke test proves only the whole-disk wipe path. Back up first
  and treat “Keep Windows” as try-at-your-own-risk until this entry
  is retired. See [Building](building.md#installation-scope).
- **x86-64 UEFI with Secure Boot disabled only.** BIOS/CSM is
  unsupported. Secure Boot must be off in firmware setup; the
  installer refuses enabled or contradictory evidence rather than
  guessing. There is no signed shim and no MOK enrollment.
- **No encryption.** Installs are plaintext Btrfs: no LUKS, no TPM.
  A BitLocker-locked Windows volume cannot be opened or shrunk
  until it is unlocked or decrypted in Windows.
- **No manual partitioning, free-space installs, or partition
  replacement.** Only whole-disk wipe and the guided NTFS shrink.
- **Installation needs the network.** The ISO does not embed the
  payload; `bootc install` downloads the exact signed digest from
  GHCR. A registry outage means no install.
- **Windows fast startup** leaves NTFS volumes hibernated: Rowyn
  mounts them read-only and the installer refuses to shrink them.
  Restart Windows or turn fast startup off, then retry. See
  [Windows drives](windows-drives.md).

## Updates and rollback

- **Cross-version upgrade/rollback qualification is outstanding.**
  Boot-health rollback is exercised by source tests and on the
  maintainer's machine; a full old-image → new-image → broken-image
  → rolled-back VM run is not yet part of CI. Do not treat rollback
  as proven on your hardware/firmware combination.
- **Channels:** testing takes every green build at once; stable
  advances only to a digest that has soaked on testing for at
  least 48 hours. See [Update channels](update-channels.md).
- **One update signing key.** `keys/update.pub` in every image is
  the only trust anchor for updates. Rotating or revoking it
  requires an image signed by the old key; there is no key-loss
  recovery yet. Keep the CI signing secrets backed up offline.
- **`zstd:chunked` is not shipped.** It failed client proof
  (a ~169 GB unpacking blow-up; see [Updates](updates.md)) and
  lives only on the `:spike` tag for whoever wants to retest it.

## Hardware and daily use

- **VM-tested, hardware coverage limited.** Installation, reboot
  persistence, networking, Flatpaks and rootless containers passed
  UEFI VM testing on specific artifacts. That does not establish
  compatibility with your laptop, dock, GPU, Wi-Fi firmware or
  printer. Report what you find — see [Support](support.md).
- **Boot-health sees three things only**: os-release identity,
  the kernel module tree, and a live graphical session. It cannot
  see network, audio, sleep/resume or “desktop loads but is
  unusable”. See [Boot health](boot-health.md).
- **Gaming caveats:** kernel-level anti-cheat titles generally do
  not run; `sched_ext` is a closed no-go for this cycle and the
  xpadneo driver is deferred (unsigned DKMS). See
  [Gaming](gaming.md).
- **Windows VM GPU passthrough** is a documented technique, not a
  supported feature; image updates will not preserve hand-tuned
  kernel arguments. See [A Windows 11 VM](windows-vm.md).

## Moving from Windows

- **Move In is a one-time import, not a sync**, and only covers the
  six known profile folders plus bookmarks, wallpaper, Sticky
  Notes, your fonts and staged game saves on the Windows install
  partition. Other drives, OneDrive placeholders and AppData game
  saves need the routes in [Coming from Windows](coming-from-windows.md).
- **Adobe-class applications have no native equivalent.** Move In
  names the honest alternative (or says there is none); files that
  must stay in the original application belong in Bottles or a
  Windows VM.
- **Passwords and browser sessions are never copied.** Use your
  password manager's sign-in/export path and browser sync; Move In
  moves bookmark files only.
