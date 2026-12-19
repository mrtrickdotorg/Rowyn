# Update channels: stable and testing

Rowyn publishes **one image on two channels**:

- **stable** — the default channel; every Rowyn install follows it
  unless its owner switches.
- **testing** — the fast ring, for people who want each verified
  build as it lands and are willing to report what breaks.

Both tags point at **signed, verified derivative digests** built by
the same pipeline: it builds once, signs once, verifies the
signature, and only then points a tag at that digest. Testing is
never a different, less-checked build — it is the same digest,
earlier.

## The cadence: stable soaks for 48 hours on testing

**Stable advances only to a digest that has already sat on
testing for at least 48 hours** (`ROWYN_STABLE_SOAK_SECONDS` in
`.github/workflows/build.yml`). Every green build moves testing to
the new digest immediately; the promote job then moves stable to
the *previous* testing digest once its recorded testing-entry time
is at least 48 hours old. The time is kept in a digest-keyed,
annotated Git tag (`rowyn-testing-since-<digest>`), not the image's
`Created` timestamp: image timestamps are fixed to keep builds
reproducible. A digest with no existing timer starts its soak at the
current promotion, so legacy state and missing records fail safe.
Registry inspection errors other than a confirmed missing tag stop
promotion. Until the soak completes stable holds exactly where it
was. The first promotion ever (no previous testing digest)
establishes both channels from the same digest.

In practice stable therefore lags testing by roughly one build
and at least 48 hours: a bad week on testing is caught by the
people who chose the fast ring, and by boot-health on their
machines, before the default channel sees it. Machines following
testing get every green build at once; machines following stable
get the soaked one.

## Switching channels

In the Hub: **Updates → Update channel** shows the channel the
booted deployment follows and offers the switch to the other one.
Underneath:

- the Hub runs its fixed branch-switch action, which calls
  `rowyn-bootc-guard switch-testing` (or `switch-latest` for
  stable) — a fixed-argv, passwordless-sudo gateway; no other image
  reference can be requested through it;
- the guard switches (or upgrades, when already on the target tag),
  and records the choice as `Channel=` in
  `/etc/rowyn/update-policy.conf` — seeded from the shipped default
  the first time — so the automatic stager follows the same channel
  afterwards;
- `rowyn-safe-upgrade` (manual staging from the Hub, and the
  watcher's automatic staging) reads that policy file and stages
  from the followed channel's ref; a machine whose booted tag
  disagrees with the policy channel stages a switch, so the two can
  never silently drift apart.

Switching back is the same action in the other direction; nothing
about the machine's data changes either way, and every deployment
keeps bootc's normal rollback.

When both tags point at one digest — the common case right after a
promotion, while stable's digest is the one testing just served —
the switch finds the machine **already running the target
channel's build**: only the tag its deployment carries differs,
and bootc refuses to "switch" to the deployment already booted.
That case completes as a channel change, not an error: the guard
(and the stager) verifies that the target tag's digest is the
booted image's own digest, records the channel, and reports
*Already running this build; channel set to …* — future updates
then follow the newly recorded channel, and the next promoted
build stages normally. When the tags differ (testing is ahead by
its soak window), the switch stages the target channel's digest
like any other update.
