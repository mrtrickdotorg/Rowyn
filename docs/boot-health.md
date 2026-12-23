# Boot health and update rollback

Rowyn replaces the whole operating system with a staged image and reboots into
it. `rowyn-boot-health` is the gate that decides whether the booted image is
actually usable, and moves the machine back when it is not.

It is Rowyn's own implementation for systemd, bootc and Ubuntu. There is no
greenboot, no GRUB boot counter, no ostree state, and no upstream helper: the
image's `/boot` is managed by bootc, so the greenboot rollback story does not
exist here.

## What happens on a boot

A timer (`rowyn-boot-health.timer`, 90 s after boot) runs
`rowyn-boot-health boot` once.

Every boot runs three bounded checks, including on a deployment that has
already been confirmed healthy:

| Check | Passes when |
| --- | --- |
| `identity` | `/usr/lib/os-release` still says `NAME="Rowyn"` and `ID=rowyn` |
| `kernel-modules` | `/usr/lib/modules/$(uname -r)` exists and is not empty |
| `desktop` | `graphical.target` and `display-manager.service` are both active, and logind reports an active greeter session or a user session whose `Service` is the display manager, all within the grace period (90 s) |

The session requirement is the point of the check. A display-manager unit
that is active says nothing about its greeter: SDDM stays up with no login
screen when the greeter process dies (the 2026-12-03 failure), so a boot that
only checked the unit counted as healthy while a TTY was the only way in. A
`Class=greeter` session counts whatever its type. A user session counts only
when logind reports `Type=wayland` or `Type=x11` **and** the session's
`Service` is `sddm`: a TTY login does not count, and neither does
`startplasma-wayland` run by hand from that TTY — the workaround a user reaches
for when the greeter is dead. Without the service rule that workaround was
recorded as a healthy boot. If logind cannot be read at all, the check fails
rather than guessing.

Passing records the digest as **known good**. A known-good deployment is still
checked on every boot, because `/etc` survives image updates and user data
drifts: a previously good image can stop reaching the desktop. A failure is
recorded honestly in `last_boot` (`healthy: false`, with the same check detail
and logind evidence), but it is **never** counted toward quarantine or rolled
back — a previous deployment does not repair drift in `/etc`, and rolling back
a working system over one bad boot is worse than the bad boot.

Failing increments a per-digest counter. At the third failure the digest is
**quarantined**, `bootc rollback` moves the machine to the previous
deployment, and the helper reboots. Quarantine is permanent until an
administrator clears it, so the same bad image cannot be staged and booted
again by accident.

## Why the machine cannot bounce

Two guards, both recorded per digest in the state file:

* a quarantined digest is never used as a rollback destination;
* each digest gets at most two rollback attempts, the second only after a
  10-minute cooldown.

So a rollback target that is itself broken cannot send the machine back to the
digest that triggered the rollback. `bootc rollback` takes the shared
`/run/rowyn-bootc.lock` that the staging helpers hold; a busy lock defers the
attempt without spending one. When the rollback succeeds but the reboot request
fails, the rollback entry's `last_error` records that instead of reporting a
clean recovery, and a failed `bootc rollback` is recorded
with its error instead of retrying forever. If both deployments are unusable
the machine stays put and says so.

## What it deliberately does not check

Network, audio, Flatpak, printing, user services and `/etc` policy are out of
scope. The desktop check sees that a session exists, not that it is usable: a
greeter or desktop that appears and then misbehaves is not judged here. A user
who stopped a service or unplugged a cable must not trigger a rollback: that
failure would survive the rollback and could only create a reboot loop. The
checks cover invariants the image owns.

If `bootc status` itself is unavailable or the booted deployment has no
readable digest, the boot cannot be attributed to a deployment — but it is
still judged by the checks, which need no bootc. Three consecutive
unattributed failures trigger exactly one rollback attempt; a persisted
flag bars another until a boot is attributable again, so an unattributed
loop cannot bounce the machine between deployments. A working desktop
with a broken bootc CLI is recorded healthy and rolls nothing back.

## State

`/var/lib/rowyn/boot-health.json`, mode 0644, written atomically (temp file,
fsync, rename, parent fsync) and only by root. It contains image digests,
timestamps, failure counts and reasons — never credentials or hostnames — plus,
on a session-only desktop failure, the logind snapshot described below, whose
`list_sessions` table includes the account names logind reports. The Hub and
`rowyn-report` read it as an ordinary user; a report is scrubbed locally and
meant to be reviewed before sharing.

When the `desktop` check fails only because no graphical session is visible,
the record also carries what logind actually reported: the
`loginctl list-sessions` table and each session's `class`, `type` and `active`
value, including the sessions that did not qualify and any error that stopped
logind from being read. It is stored under the desktop check's `logind` key in
`last_boot.checks`, and copied into the quarantine record when that boot
quarantines the image, which then outlives later boots — so
`rowyn-boot-health status` explains a quarantine without reproducing it. The
snapshot is bounded (16 sessions, 4 KiB of table) and is not recorded for a
boot whose desktop check passed.

A corrupt state file is preserved as `boot-health.json.corrupt` and logged; it
is never silently reset.

## Commands

```bash
rowyn-boot-health status                 # recorded state as JSON (no root)
rowyn-boot-health check                  # run the checks, write nothing
sudo rowyn-boot-health boot              # the timer path
sudo rowyn-boot-health clear-quarantine sha256:…
sudo rowyn-boot-health quarantine sha256:… manual
```

Clearing a quarantine only allows the digest to be staged again; it does not
update or reboot anything.

The Hub's boot-health panel runs the same helper: clearing a quarantine there
confirms first, then calls `clear-quarantine -` through the sudoers allowlist
with the digest on stdin, after checking the digest is still quarantined in the
record it reads itself. Reading a quarantine never needs elevation.

### Exercising the panel without root

A debug build of the Hub can read a fixture record instead of the real one, so
the panel and its confirmation can be checked on a machine that has never
written a record or judged a boot:

```bash
cat > /tmp/boot-health.json <<'JSON'
{
  "schema_version": 1,
  "known_good": {"sha256:<64 hex>": {"version": "0.0.9"}},
  "failures": {},
  "quarantined": {"sha256:<another 64 hex>": {"reason": "downgrade",
    "quarantined_at": "2026-11-22T10:12:00Z"}},
  "rollback": {},
  "last_boot": {"digest": "sha256:<the known-good one>", "healthy": true,
    "recorded_at": "2026-11-22T10:15:00Z"}
}
JSON
ROWYN_BOOT_HEALTH_PATH=/tmp/boot-health.json cargo run -- --page Updates
```

Digests must be `sha256:` plus 64 lowercase hex characters; the panel's model
drops a row that is not, and `reason` picks the label (`unhealthy-boot`,
`downgrade`, `manual`).

The override is compiled out of release builds, and it only relaxes the
ownership check for the file it names: the fixed
`/var/lib/rowyn/boot-health.json` still has to be a root-owned, non-world-writable
regular file. Clearing from a fixture still runs the real privileged helper, so
the clear only succeeds when that digest is genuinely quarantined in the real
record — the fixture exercises the panel, the confirmation, and the refusal
messages, not the write.

## Update policy

`/etc/rowyn/update-policy.conf` (defaults in
`/usr/share/rowyn/update-policy.conf`) adds two keys to the existing
automatic-staging gates:

| Key | Meaning |
| --- | --- |
| `Channel` | `stable` is the only published channel; anything else is refused rather than silently mapped |
| `AllowDowngrade` | `no` refuses a staged image older than the booted one |

The downgrade guard runs in `rowyn-safe-upgrade` before the staged deployment
is finalized. A refused downgrade is quarantined through the same state file,
so if the deployment still boots it is rolled back like any other bad image.
Versions are compared when both are dotted numbers, otherwise image build
timestamps; an unorderable pair is allowed rather than blocking an update.

## The greeter account (black screen, working TTY)

A black screen with a working TTY is not always a compositor or GPU failure.
On an image built with `systemd-sysusers`, the `sddm` account can carry a
shadow record whose last-change date is 0 — "password never set". `pam_unix`
reads that as an *expired* password and enforces the change even for the
greeter, so the greeter's PAM account phase fails:

    pam_unix(sddm-greeter:account): expired password for user sddm (root enforced)
    Greeter stopped. SDDM::Auth::HELPER_AUTH_ERROR

SDDM then stops the greeter and leaves VT 1 blank. Two things make this look
like separate bugs: the login screen never appears, and after a suspend the
machine restores the *display-manager* VT — that same blank one — so waking
looks like "the screen never comes back".

`rowyn-greeter-account` (an `ExecStartPre=-` on `sddm.service`, after the
configuration restore) normalises the record before every start: password
locked, never expiring, account not expired. A deliberately set password on
the greeter account is reported and left alone. The Containerfile also runs
the helper at build time so a fresh image is correct before first boot; the
drop-in repairs machines already installed, where `/etc/shadow` survives an
image update.

Check it with `passwd -S sddm` (`L` is correct) and `chage -l sddm`
(`Password expires : never`). To repair a running machine without an update:

    sudo chage -d "$(date +%F)" -M -1 -I -1 -E -1 sddm
    sudo systemctl restart sddm

## Limits

This is a first-boot gate, not a full qualification harness. It cannot see a
desktop that starts but is unusable, and it says nothing about hardware
coverage. Cross-version upgrade and rollback qualification is still tracked
separately in the project status.
