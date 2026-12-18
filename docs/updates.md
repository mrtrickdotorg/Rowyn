# Updates: small downloads, two-day freshness

Rowyn's update goal is that a machine can take the latest packages
and security fixes every two days without downloading gigabytes to do it.
Two mechanisms are live today, and a third is built but held back
until its proof passes:

1. **Layered by change frequency** — the image is built as a stack
   of layers grouped by how often their contents change, and an OCI
   client (bootc/ostree) only downloads layers whose digest it does
   not already have.
2. **zstd compression** — layers are published with zstd instead of
   gzip: the whole image is ~300 MB smaller and decompresses much
   faster.
3. **Reproducible builds (proven 2026-11-21)** — CI builds with a
   pinned Buildah, `--source-date-epoch` set to a fixed project
   epoch and `--rewrite-timestamp`, and install layers that
   strip apt lists, caches and logs. Rebuilding an unchanged tree
   now produces the *identical* digest — see "Reproducibility
   status" below — so a no-change day is a zero-byte day, and
   every rebuild is compared with the digest recorded for the
   same source revision and package set, so the claim cannot
   regress silently. The rebuild cadence that depends on
   this proof was enabled on 2026-11-21 and set to every two
   days on 2026-11-25 — see "Rebuild cadence" below.

Channels (stable/testing) are covered in
[update-channels.md](update-channels.md); this document is about the
size and cadence of what a client downloads.

## The layer map

Sizes are compressed bytes from the published manifests, measured
2026-11-19. "Before" is the last monolithic build (`a30e8bd`,
2026-11-16, gzip); "after" is the first grouped build (`98a4a04`,
zstd). Layers not listed individually are small config/copy steps.

| Group | Before (gzip) | After (zstd) | Contents |
| --- | ---: | ---: | --- |
| Ubuntu base | 42,719,562 | 36,912,525 | `ubuntu:26.10` base image |
| Builder output (bootc) | 119,207,030 | 104,724,723 | `COPY --from=builder /output` |
| linux-firmware | *(in core)* | 737,722,295 | firmware blobs; huge, changes rarely |
| Core system + kernel | 1,286,029,168 | 455,558,483 | bootc/podman/dracut stack, kernel, drivers |
| Desktop (KDE Plasma) | *(in monolith)* | 1,045,480,702 | ubuntu-minimal/standard, Plasma, KDE apps, VPN clients, Hub runtime libraries |
| PIM / productivity | *(in monolith)* | 126,313,586 | KMail/KOrganizer, printing/scanning, virt-manager/qemu |
| Gaming | *(in monolith)* | 19,897,662 | Mesa/Vulkan helpers, gamemode, corectrl, steam-devices |
| Fonts / media | *(in monolith)* | 46,976,873 | fonts-noto, ffmpeg/gstreamer, orca |
| No-recommends runtime | *(in monolith)* | 2,799,623 | flatpak, distrobox, fuse-overlayfs |
| NVIDIA driver set | *(in monolith)* | 464,950,439 | signed open kernel modules + userland |
| Monolith total (all groups above) | 1,882,992,389 | — | |
| Initramfs | 92,799,740 | 85,324,969 | dracut output for the single kernel |
| Hub binaries + config layers | ~113,000,000 | ~106,000,000 | Hub, helpers, units, branding |
| **Image total** | **3,431,636,725** | **3,134,080,757** | |

The installed package set is unchanged by the split: a
name+version comparison of `dpkg` status between the last
monolithic image and the first grouped image shows the same 2,407
packages, with differences only where the Ubuntu archive itself
moved between the two build dates (a kernel ABI bump 7.3.0-10 →
7.3.0-11 and 19 point updates).

### Desktop split (2026-11-28)

The desktop row above was the map's honest weak spot: one layer
carrying the backbone, the Plasma session, the KDE applications,
the integration extras and the Hub/VPN runtime, so any one desktop
package's update re-downloaded all ~1.05 GB. The desktop set now
installs as five frequency groups — a partition, not a new set:
the post-split build's package fingerprint is identical to the
pre-split build's (`7e79abf3…`), so the installed set is the same
2,407 name+version pairs with zero archive drift between the two
builds. Measured from the published manifests (pre-split
2026-11-27 build; post-split `8ff5e21`, 2026-11-28):

| Desktop group | Bytes (zstd) | Contents |
| --- | ---: | --- |
| *(old single desktop layer)* | 1,040,617,203 | everything below in one layer |
| desktop-backbone | 73,458,367 | ubuntu-minimal/standard, CLI tools, NetworkManager/PipeWire/Plymouth, tzdata |
| desktop-session | 805,432,296 | Plasma, KWin, SDDM, Breeze, shell KCMs (carries the Qt/KF framework closure) |
| desktop-integration | 16,660,747 | Kup, accounts/KIO workers, add-on packs, fprintd |
| desktop-apps | 112,087,482 | Gwenview, Okular, Kate, Elisa, Haruna, Spectacle-class apps, system monitor |
| desktop-hub-vpn | 48,122,793 | Hub WebKit runtime libraries, openconnect/VPN clients, firewalld |

The five groups sum to slightly more than the old layer
(1,055,761,685): a file several groups modify is stored in each
of their layers. The image grew from 58 to 62 layers. The split
is a one-time layer-structure change — clients took one larger
download when it landed; every update since is incremental by
group.

### Base move: Ubuntu 27.04 (2026-12-02)

Rowyn now builds on Ubuntu 27.04 (Tenacious T-Rex) instead of
26.10. The digest pin moved from
`sha256:29ac5e68db830ab61b7d77c1ffdb78c73f0631de88a5d77bf4399868f64f38dd`
to `sha256:cd7b86fb382c5c911a75d4fafb0a1aa9dcf60e6685c801808d620ebb0f4754bd`,
and the daily pin workflow tracks 27.04 from here on. The layer
map above is otherwise unchanged in structure (the same groups,
the desktop split included); the image is 62 layers and
3,025,033,987 compressed bytes, and the installer ISO built from
it is 4.84 GB.

27.04 is a development branch, and that changes what "current"
means: the archive churns daily, so package versions move under
the pin between cycles in a way a release archive's do not. The
guarantees that protect clients are unchanged — the fixed build
epoch, the input-scoped source revision, and the rule that
`:stable` only ever promotes a build whose whole pipeline ran
green — and the two-day cadence absorbs archive churn the same
way it absorbed 26.10's: a cycle that catches the archive
mid-transition fails red and promotes nothing, and the next
cycle heals it.

The package set re-baselined with the base, as it had to: the
2,407-package manifest was the 26.10 record, and the 27.04 image
carries 2,401 packages (fingerprint `c2dfa68e…`, replacing
`7e79abf3…`). Against the saved 26.10 name+version list that is
49 added, 55 removed and 1,106 version changes — a new release
archive, not drift: FFmpeg 8.1 → 9.0, Boost 1.90 → 1.92, Perl
5.42 → 5.44, systemd 261 → 262, kernel 7.3.0-11 → 7.3.0-9 (the
development archive's current build). Nothing was dropped to
make the build pass. The one deliberate removal is upstream's:
Plasma 6.7 no longer ships an X11 session — `plasma-session-x11`
is an empty transitional package in tenacious and KWin's X11
binaries left the default closure with it — so Rowyn's desktop
is Wayland-only, like Kubuntu 27.04 itself. Xorg stays in the
image: SDDM's greeter still runs on it.

Reproducibility re-proved on the new base: two CI builds of the
same commit produced the identical image digest
(`sha256:6ed0da9d…` as published; `:stable` and `:testing` serve
the promoted form, `sha256:e5ccc56d…`), and the ledger holds a
single record for the pair.

The installer ISO needed one fix of the same kind. The live
environment installs the Kubuntu 26.10 reference package set —
there is no 27.04 live media to pin yet, and the reference stays
26.10 — but 24 of its names no longer exist in the tenacious
archive (the FFmpeg, Boost and Perl transitions above, plus
single-library soname bumps). `build/ubuntu-live-packages.py`
now resolves those reference names to their verified 27.04
successors (`RENAMED_DEBS`) for both install and parity; the
reference manifest itself is untouched, and the live set's size
is unchanged at 2,166 installed debs.

Since 2026-12-18 a library bump no longer needs a code change at
all. When `apt-cache pkgnames` does not list a `lib*` name from the
reference set, the build takes the name apart into its family and
version tail (`libplacebo|360`, `libboost-thread|1.90.0`,
`libx265|-216`), picks the newest package of that family the
archive actually ships, and installs it instead; non-library names
and families that disappeared are still left for apt-get to report.
The mapping used is recorded in
`/usr/share/rowyn/live-package-renames.json` on the live image and
read back by parity verification, so the two steps agree even if the
archive moves between them. `RENAMED_DEBS` remains for non-library
renames and explicit pins.

### Greeter fix: SDDM runs on Wayland (2026-12-03)

The 27.04 image's first install on real hardware (an HP
EliteBook, 2026-12-03) booted to a dead login screen: the
system came up fully — a TTY login worked and
`startplasma-wayland` from it produced a healthy desktop —
but SDDM's greeter never presented a usable display. The
sentence in the base-move entry above, "SDDM's greeter still
runs on it [Xorg]", was the defect: the shipped greeter
config pinned `DisplayServer=x11`, a choice made before
Plasma 6.7 removed the X11 session, and Xorg came up on the
machine with no usable screen while the greeter process
itself had died. Flipping the pin to Wayland on the machine
did not help either, for a second, independent reason: the
config carried no `[Wayland]` section, so SDDM 0.21 fell
back to its default Wayland compositor, `weston`, which the
image does not install — `kwin_wayland` was present all
along but nothing pointed SDDM at it.

The shipped config (`20-rowyn-desktop.conf`) now runs the
greeter on Wayland with kwin as its compositor:

- `DisplayServer=wayland`, the `[X11]` Xsetup stanza dropped
  (Xorg stays in the image for XWayland and user X11 apps)
- `[Wayland] CompositorCommand=kwin_wayland --drm
  --no-lockscreen --no-global-shortcuts --locale1`
- `GreeterEnvironment` gains
  `QT_WAYLAND_SHELL_INTEGRATION=layer-shell`

Two greeter inputs the config already referenced were only
ever present by dependency closure, if at all; they are now
named packages in the desktop-session group:
`layer-shell-qt`, `libqt6virtualkeyboard6`,
`qml6-module-qtquick-virtualkeyboard`, and
`qt6-virtualkeyboard-plugin` — the last of these is the one
that actually carries the Qt platform-input-context plugin
the greeter loads for the pinned `qtvirtualkeyboard` input
method (in tenacious the library packages alone do not).
The image smoke now asserts both plugin files and the
shipped greeter config, so a greeter regression fails the
build instead of a first install.

### Why that fix did not reach the machine (2026-12-05)

The Wayland greeter fix shipped in the image, but the machine
that hit the bug kept booting to a dead screen after every
restart. The file was correct in the image and stale on the
machine, because of where it lives. `/etc` is the one tree an
image update does not replace: bootc merges a new
deployment's `/etc` into the running one and keeps local
changes. The 12-03 diagnosis had edited
`/etc/sddm.conf.d/20-rowyn-desktop.conf` on that machine, so
its hand-written copy — `DisplayServer=wayland` with no
`[Wayland]` section, which leaves SDDM falling back to the
uninstalled `weston` — shadowed the corrected file in every
image the machine booted. A fresh install would have been
fine; that machine could never heal by updating.

The greeter configuration is now delivered from the
immutable side and re-materialized over the mutable one.
`shared/installed-desktop-defaults.sh` writes
`/usr/share/rowyn/sddm/20-rowyn-desktop.conf` (and the same
content to `/etc` for a first boot), and an
`sddm.service` drop-in runs `/usr/libexec/rowyn-greeter-config`
as `ExecStartPre`. That helper restores the `/usr` copy
whenever `/etc` differs and logs the repair, so a stale edit
heals on the next boot instead of pinning the machine to a
bad greeter forever; a matching file is not rewritten.
`/etc/sddm.conf` still outranks every drop-in, so the helper
reports a `DisplayServer`/`CompositorCommand` pin there
rather than editing a file the image does not own. A
deliberate local override belongs in a later drop-in such as
`/etc/sddm.conf.d/60-local.conf`, which still wins.

A machine stuck at a dead login screen today can be healed
without waiting for the update, from its TTY:

```bash
sudo tee /etc/sddm.conf.d/20-rowyn-desktop.conf >/dev/null <<'EOF'
[General]
DisplayServer=wayland
InputMethod=qtvirtualkeyboard
GreeterEnvironment=QT_IM_MODULE=qtvirtualkeyboard,QT_WAYLAND_SHELL_INTEGRATION=layer-shell

[Wayland]
CompositorCommand=kwin_wayland --drm --no-lockscreen --no-global-shortcuts --locale1

[Theme]
Current=breeze
ThemeDir=/usr/share/sddm/themes
CursorTheme=Breeze
EOF
sudo systemctl restart sddm
```

The image smoke now also asserts the `/usr` copy, the
helper, and the drop-in, so a config that only exists in
`/etc` fails the build.

## What a typical update downloads

A client downloads only the layers whose digests it has never
seen. With the grouped layout, a typical day changes at most a
group or two:

- A desktop package security update re-downloads only its own
  desktop group (see the split table above): a Plasma/KWin fix
  pulls **desktop-session** (~805 MB — still the honest worst
  common case, because the Qt/KF framework closure lands in the
  first KDE group that installs), a KDE app update ~112 MB, a
  WebKit or VPN update ~48 MB, a backbone update ~73 MB and an
  integration update ~17 MB — never the whole desktop set, and
  never the whole image.
- A kernel update downloads **core** (~456 MB) plus the
  **initramfs** (~85 MB); a firmware update downloads
  **firmware** (~738 MB) — both are infrequent.
- A gaming-stack update is ~20 MB; a PIM update ~126 MB.
- A day on which nothing changed downloads nothing: the rebuild
  produces the identical digest, so the watcher treats it as a
  no-op (see "Reproducibility status" below).

## Reproducibility status

**Proven 2026-11-21.** Two consecutive CI builds of commit
`1503da0` (runs 44862598017 and 44866139988) produced the
**identical** image digest
`sha256:2e25ca15781b201e07bb899d2e26c3cc019e4280f46f561facc3421728013b8c`,
with all 56 layers byte-identical and the two manifests
byte-identical. The November 19 measurement that opened this
work — two builds of `98a4a04` differing in 17 of 55 layers —
is closed out; every cause found was fixed at its source:

- **Storage-driver variance (the Nov 19 lead blocker).** The two
  forensic builds had silently run different graph drivers
  (btrfs vs overlay), whose differs disagree on entry ordering,
  hardlink emission and whiteout form. The provisioning action
  now pins `driver = "btrfs"` in storage.conf before the store
  is first opened, and the pinned compressed-storage setup has
  used it since.
- **Differ ordering inside the payload.** The builder stage's
  `/output` tree is packed as a name-sorted, mtime-clamped tar
  and extracted in a RUN step, so its shipped layer has a single
  producer with a stable entry order.
- **Install-step residue and build-host data.** Every install
  tail now removes dpkg/apt locks, `/etc/.pwd.lock`,
  `/run/adduser`, dracut's `/run/tmpkbd.*` temp dirs and the
  blkid cache (which recorded the build runner's own loop
  device and filesystem UUID); the command-not-found metadata's
  recorded inode/device numbers are zeroed; the plymouth step's
  alternatives log is truncated; the build-time plocate database
  is dropped (the on-device timer rebuilds it); the rootfs
  normalization empties `/boot` and `/var` in place so whiteout
  form is deterministic; the NVIDIA step mounts a tmpfs over
  `/boot` so its trigger-regenerated initramfs never enters the
  layer.
- **Per-machine identity material.** `/etc/machine-id` is
  emptied, SSH host keys and the build runner's resolv.conf stub
  are removed (sshd-keygen and systemd generate them per
  machine), the iSCSI initiator name is normalized, and the
  ssl-cert snakeoil pair is deleted — `ssl-cert.service`
  regenerates it on first boot.
- **Build-day stamps in /etc/shadow (found 2026-11-28).** The
  November proofs all ran within one calendar day, which hid a
  slower drift: package postinsts stamp the users they create
  with the build's calendar day (days since epoch) in the
  last-password-change field, so a same-inputs rebuild on the
  next day differed in every install layer whose postinsts
  create users (the 2026-11-28 repeat of the 2026-11-27 build
  failed the ledger on exactly this, 20784 vs 20785). Every
  install tail now zeroes that field in /etc/shadow and its
  backup; the image ships no interactive account, so the field
  is inert on the target. Verified in the shipped image: every
  entry's field is 0.
- **Compiled-binary variance.** rustc emits DWARF location lists
  in parallel-codegen completion order, so the bootc binaries'
  debug sections differed between builds even when every code
  section was byte-identical, and the GNU build-id — hashed
  over the unstripped output — preserved that variance after
  stripping. The builder stage now strips the four binaries and
  removes the build-id note; the image also got ~94 MB smaller.
- **History mount checksums.** Buildah appends each bind
  mount's stage image digest to the RUN step's history
  `created_by`, and stage digests are themselves not
  reproducible (copier/differ walk order inside the stage
  builds) — with all layers matching, those suffixes were the
  only differing bytes left in the config. A "Normalize image
  history" step in the Build job round-trips the image through
  an OCI layout and strips the `:sha256:…` suffixes (commands
  stay) before the publish pushes run. Verified offline first:
  stripping the suffixes made two real builds' configs
  byte-identical.

The installed package set is unchanged by all of this: the
final build's name+version manifest is the same 2,407 packages
as the November 19 grouped image, with zero differences.

### Cross-commit stability

The proof above is same-commit: two builds of one tree. The
first daily rebuild exposed the gap — it built a tree one
docs-and-workflow commit ahead of the morning's build and
differed in 50 of 56 layers at byte-identical sizes. The config
diff isolated the only two independent variables, both scoped
to HEAD rather than to the image's inputs:

- the build epoch was the HEAD commit's timestamp, and
  `--rewrite-timestamp` clamps every file mtime to it, so each
  new commit re-stamped every layer;
- the source-revision stamp was the HEAD commit, carried in the
  `org.opencontainers.image.revision` label and in
  `/usr/share/rowyn/build-info.json`.

Both are now input-scoped, in `.github/workflows/build.yml`:

- `ROWYN_SOURCE_DATE_EPOCH` is a fixed project constant — the
  timestamp of the repository's first commit (2026-10-25) —
  used for the Buildah build, the ctx mtime pin and the
  promoted derivative's `--timestamp`. It never moves; moving
  it once would re-stamp every layer for every client.
- `ROWYN_IMAGE_INPUT_PATHSPEC` lists every path whose content
  can change the image's bytes (the Containerfile, `shared/`,
  `keys/`, `docs/assets/`, the Hub generator and its overlays,
  the asset fetcher with its in-tree pins, the derivative
  inputs, the build workflow itself and the storage
  provisioning action; generated trees are covered through
  those committed provenances). The stamp is the last commit
  that touched the pathspec, derived in the Build job from a
  full-history checkout. `build/tests/test_image_inputs.py`
  asserts every Containerfile COPY source is covered, so a
  future input cannot silently escape the stamp.

Semantics: a commit that changes no image input — docs, tests,
unrelated workflows — produces the *identical* image digest,
layers, config and manifest. A commit that changes one input
moves only the layer(s) built from it, plus the small
build-info layer whose stamp legitimately changed. Archive
changes behave as before: only the affected group layers move.

**Proven 2026-11-21.** Three CI builds exercised the three
cases back to back:

- The fix tree (6388718) built twice — push run 44941428346
  and dispatch run 44946272351 — produced the identical base
  digest `sha256:ec1a7dca…` and the identical `:stable`
  derivative `sha256:307deca5…`.
- A whitespace-only README commit on top (a93bed0, dispatch
  run 44950000524) reproduced both digests exactly; the stamp
  stayed at 6388718, the last input-touching commit.
- A comment-only change to one input
  (`shared/99-rowyn-sunshine-uinput.rules`, in the tree built
  by dispatch run 44955771558 at ce90703, stamp 0874171)
  changed exactly 2 of 55 layers: layer 29, the rules file's
  own layer, and layer 49, the build-info stamp layer — a few
  kilobytes of client download instead of ~2.9 GB.

The final build's package manifest is the same 2,407 packages
as the November 19 grouped image, so no archive drift touched
any of the three proofs. One transition cost: the first build
under the fixed epoch re-stamped every layer once — the epoch
value itself moved from the then-current commit time to the
constant — so clients took one full download when the fix
landed. Every build since is incremental by input. A
companion gate in the same workflow now skips the release
entirely for pushes that touch no image input; the identical
digests above are what make that skip safe.

### Reproducibility ledger

Cross-commit stability turns "same inputs, same digest" into a
checkable claim, and the daily rebuild is where it is checked. The
archive is the one input the image does not pin, so the payload
stamps its installed name+version set — `sha256` over the sorted
`dpkg-query` output — into
`/usr/share/rowyn/package-fingerprint` while the dpkg database
still exists (`/var` is deleted afterwards).

The Build job records every build under a registry tag naming both
inputs, `repro-<source revision>-<package-set prefix>`, pointing
at the digest that pair produced. A later build of the same pair
reads that record: the same digest is a quiet day, and any other
digest fails the run with the recorded and rebuilt digests named.
The check sits in the Build job, which `sign` and `promote` need,
so a drifted rebuild is never signed and never advances
`:stable`/`:testing` — the failure is the signal that an unpinned
input (a moved URL, a new download step, a changed build host)
entered the image, and it repeats on every run until that input is
pinned again.

What the ledger cannot catch is inherent: when the package set
moves, the pair is new, so there is no earlier digest to compare.
That case is the layer map's to bound, and the fingerprint at
least makes it visible which of the two happened.

## The installation source carries the update key

A release has two digests and they are not interchangeable: the
digest the **build job published**, which the installer ISO
installs, and the digest of the **promoted derivative**, which
`:stable` and `:testing` serve to updates. Three things meet in
the gap between them and only agree by construction.

- The ISO records the build digest in
  `/etc/rowyn-installer.env` (`ROWYN_SOURCE_IMAGE`) and installs
  exactly that digest; its update target is the fixed
  `ghcr.io/mrtrickdotorg/rowyn:stable`.
- That live ISO ships the image's own
  `/etc/containers/policy.json`, which for
  `ghcr.io/mrtrickdotorg/rowyn` requires `sigstoreSigned` with
  `keyPath` `/usr/share/rowyn/update.pub` — the update key, with
  no fallback. `bootc install` runs with
  `--enforce-container-sigpolicy`, so the import authenticates the
  image it is installing against that policy, not against
  whatever signature happens to exist.
- The keyless `sign` job signs the build digest with the workflow
  identity and must not hold the update key
  (`test_keyless_signing_remains_identity_bound_and_uses_oidc`).
  The update key lives only in `promote`, which therefore signs
  **both** digests: the installation source, "Sign exact
  install-source image with update-channel key", and the promoted
  derivative it publishes. Each signature is verified with
  `keys/update.pub` in the same job, so a wrong key or a failed
  push fails the release rather than an install.

Signing only the derivative is not enough, and installing the
derivative instead is not a fix. A signature binds a digest, not a
tag or a repository path: promoting the source, adding a tag or
moving the repository leaves the source's signature set exactly as
it was. The promoted derivative exists to carry a rootfs marker
that makes `bootc switch` safe (see "Promotion collision guard" in
[building.md](building.md)); it is not the artifact the ISO was
built from, and the keyless signer cannot cover it in the update
key's place.

### What fails when the signature is missing

Nothing fails when the image is built, signed or promoted. The
failure lands mid-install, in the installer's Image phase, after
the target disk has already been partitioned and formatted
(`mkfs.btrfs`, `mkfs.fat`): bootc fetches the installation source
and containers/image rejects every signature it finds on that
manifest.

```text
Authenticating composefs image: Preparing import: Fetching manifest;
failed to invoke method OpenImage: None of the signatures were accepted,
reasons: cryptographic signature verification failed:
invalid signature when validating ASN.1 encoded signature
```

The user's disk is already wiped at that point, the ISO cannot
recover it, and the keyless signature that is present is not the
kind the policy asks for, so there is nothing to retry or override.
This is the 3025126 regression: the migration work moved the
update-key signature onto the promoted destination alone, and
installs failed for every ISO built from a build digest that only
carried the keyless signature.

### Keeping the three in step

Three guards now fail before a user can see this, and an edit that
touches one of them without the others reintroduces the gap:

- `build/configure-live.sh` verifies the installation source with
  `/rowyn/update.pub` while the ISO is being built, so an unsigned
  source stops ISO assembly.
- `build/iso-smoke.sh` boots the built ISO in QEMU and runs the
  same `bootc_install` operation against a scratch disk before the
  ISO is signed or published, so the check is the real import and
  not only a signature lookup.
- Dispatching the ISO workflow with `negative_control` repeats that
  boot with `build/iso-smoke-guest-negative.sh`, which swaps in a
  throwaway public key at `/usr/share/rowyn/update.pub` and passes
  only on the containers signature rejection. That is the half no
  unit test covers: bootc itself refusing an untrusted source.
- `build/iso-source.py` reads the requested digest's own
  `org.opencontainers.image.revision` label. A manual dispatch must
  match it exactly: the ISO is named, signed and published for
  `source_sha` but installs the digest, and ISO 47254278906 was
  named 8b189196 and installed 3025126. Automatic runs name the ISO
  for the label instead, which is the last payload commit — a
  combined push whose tip only changes ISO or test files therefore
  publishes an ISO named for the payload it installs rather than
  failing, and a label that is not 40 hex fails closed on both
  paths. The ISO's smoke report records `revision=` and
  `source_digest=` for the artifact reader.
- `test_install_source_carries_the_update_channel_signature` pins
  the promote step (source digest, update key, verification, and
  its place before the destination signing) and
  `test_custom_installer` pins the build-time verification.

If the installation source, the policy's `keyPath`, the digest the
promote step signs, or the ISO's own verification ever move alone,
the next install fails at the Image phase; changing two of them
together is a deliberate change, not a cleanup.

## Rebuild cadence

The Ubuntu digest-pin workflow still runs daily, and on days
when the pin moves, its landed bump dispatches a build as
before — base updates are never held for the cadence. On days
when the pin does not move, the run dispatches a routine
rebuild only every two days (UTC day parity; a manual dispatch
of the pin workflow always counts as due), so archive package
and security updates are picked up on a two-day cycle instead
of waiting for the next Canonical base republication. The bump
dispatch and the routine dispatch can never both fire: they
key off opposite values of the same committed signal.

A routine rebuild also refreshes the installer ISO. The pin workflow
starts Rowyn CI with the repository token, and GitHub does not start
`workflow_run` workflows from token-started runs, so after promotion
Rowyn CI dispatches `installer-iso.yml` itself with that run's exact
image digest and payload revision. The ISO therefore wraps the same
build that moved `:stable`, not the previous one. Pin bumps use the
same dispatched path, so they refresh the ISO too.

The cadence was enabled daily on 2026-11-21, gated on the
double-build proof above, and changed to every two days on
2026-11-25. Enabling it earlier would have pushed a
multi-hundred-megabyte "update" to every client on quiet days,
which is exactly what this work exists to prevent. With
cross-commit stability (above), a quiet cycle rebuilds to the
identical digest and clients download nothing — even if
unrelated commits landed in between; a cycle with archive
changes downloads only the layers those changes touch, and a
cycle whose only commits touched one image input downloads
only that input's layers.

## Metered connections

Automatic staging respects metered connections (NetworkManager's
metered flag on the active connection, or the `AllowMetered`
update policy): while metered, the watcher defers and records
`deferred:metered`. Deferral is capped at **72 hours**: the first
metered deferral stamps
`/var/lib/rowyn/update-watcher/metered-deferred-since`, and once
72 hours of continuous deferral have passed, the next automatic
run stages anyway and records the outcome as `staged` with
reason `metered_cap` — the Hub's update card says the download
ran because the deferral limit was reached. Manual checks are
never deferred, and any run that passes the metered gate clears
the stamp, so the 72 hours must be *continuous* deferral.

## zstd:chunked — verdict: unproven, not shipped

Chunked (per-file) compression would let a client fetch only the
changed files inside a changed layer. The `:spike` tag carries
the current build for experiments. As of 2026-11-19 the client
proof has **not** been obtained: converting the spike image
requires pulling it into a local Buildah storage and re-pushing
it as `zstd:chunked`, then pulling it through the ostree client
path while measuring bytes — and the pull side repeatedly failed
from the build VM (egress drops mid-blob; the vfs storage driver
ballooned to ~169 GB unpacking a 55-layer image). No chunked
manifest was ever produced, and no ostree-path measurement
exists. Per the shipping rule — chunked only on a proven client
saving — `:stable` and `:testing` stay plain zstd, which every
OCI client already pulls efficiently at layer granularity. The
experiment remains available whenever a machine with healthy
registry access can run it.
