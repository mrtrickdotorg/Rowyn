# Security policy

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

Report it privately through GitHub: on the repository page go to
**Security → Report a vulnerability** (private vulnerability
reporting). If that is unavailable, open a plain issue saying only
that you need a private channel — without details — and the
maintainer will arrange one.

Include affected versions/digests, reproduction steps, and impact.
Expect an acknowledgement, not a timeline: Rowyn is pre-release
with a single maintainer.

## Scope notes

- The update channel trusts exactly one signing key
  (`keys/update.pub`, shipped in the image); the private key lives
  only in CI secrets. Anything that installs unsigned images,
  weakens `/etc/containers/policy.json`, or breaks the boot-health
  rollback gate is in scope.
- Installs are **plaintext, Secure Boot disabled** by design today
  (see `docs/known-issues.md`). Reports should focus on ways to
  bypass the signature/dirty-bit/Secure-Boot gates that do exist,
  not on the absence of encryption or Secure Boot support itself.
- `rowyn-report` and Hub Diagnostics scrub output best-effort on
  your machine and upload nothing. A scrubbing bypass that leaks
  credentials or private paths into a generated report is in scope.
