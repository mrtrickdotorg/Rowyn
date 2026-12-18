# Contributing to Rowyn

Rowyn is pre-release and maintained by one person moving fast:
changes land directly on `main` (no pull-request queue), and the
maintainer may rework or revert a change without a long review
cycle. If you want to change behaviour, open an issue first so the
work is not duplicated.

## Before you change anything

1. Read `README.md`, `docs/known-issues.md`, and the doc for the
   area you are touching (`docs/building.md` is the map).
2. Run the validation suite and keep it green:

   ```bash
   export PATH="$PWD/.tools/bin:$PATH"   # if you installed the pinned linters there
   ./build/validate.sh
   ```

   Validation needs Bash, Git, Python 3 with PyYAML, ShellCheck,
   `skopeo`, and `actionlint`. CI installs checksum-pinned
   ShellCheck 0.11.0 and actionlint 1.7.12; install the same
   versions locally or findings will differ. `validate.sh` fails
   loudly when a tool is missing rather than skipping quietly.
3. Say plainly what your change could only verify in CI or on real
   hardware. Source tests are contract/fixture tests — they do not
   boot the image, install to a disk, or touch physical hardware.

## Ground rules that bite

- **Push to `main`, never open pull requests** is the maintainer's
  rule for their own automation (`CLAUDE.md` is the full text).
  External changes are taken as patches attached to issues or by
  maintainer invitation; do not add PR/Dependabot automation.
- **Never force-push `main`** and never delete images or tags
  without the maintainer's explicit approval.
- Hub pages are edited in `build/hub/` only. `hub-source/` is a
  generated, gitignored tree — edits there are overwritten by the
  next port. The port is `build/ubuntu-hub-source.py`.
- The image and ISO are built by CI. Do not attempt full image
  builds to “verify” a Hub or installer change; run the contract
  suite and the Hub tests instead.
- Commit authorship and attribution rules are in `CLAUDE.md`;
  follow them for any commit the maintainer applies.

## Reporting bugs

Use the issue templates. Include the ISO build or image digest,
VM vs physical hardware, and reproduction steps. Run
`rowyn-report` on an installed system and attach its (scrubbed,
reviewed) output instead of pasting raw journals.
