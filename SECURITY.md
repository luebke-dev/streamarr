# Streamarr security policy

**[Report a vulnerability privately on GitHub](https://github.com/luebke-dev/streamarr/security/advisories/new)**

Sign in to GitHub to send a report directly to the maintainers. If you're unsure
whether a bug affects security, use the private form. Keep details out of public
issues, pull requests and Discord.

## Supported versions

Before the first stable release, we focus security fixes on the [latest prerelease](https://github.com/luebke-dev/streamarr/releases)
and the `main` branch. We welcome reports about older builds, but we can't
guarantee backports. You don't need to upgrade a running server to file a report.

## What to include

- The affected component, such as the server, a client, Coordinator, a downloader,
  the installer or Streamarr Link.
- The version, commit or image digest, plus the platform and installation method.
  If a client and server are involved, include both versions.
- What access was required, what happened and who could be affected.
- The shortest steps you have to reproduce the issue. For permission problems,
  include the account roles and the access you expected each role to have.

Only test systems you own or have permission to test. Use test accounts and
sample data. If you encounter someone else's private data, stop and describe
what you observed without copying or sharing it.

Remove credentials, private URLs and personal data from logs and screenshots.
Keep setup keys, session tokens, invitation links, login QR codes and WireGuard
profiles out of the report.

## Coordinated disclosure

We'll follow up in the private GitHub report to confirm the impact and agree on
when to share details. Please tell us if you have a disclosure date in mind or
want credit under a particular name. We'll share fixes and mitigations through
[security advisories](https://github.com/luebke-dev/streamarr/security/advisories)
or [release notes](https://github.com/luebke-dev/streamarr/releases).
