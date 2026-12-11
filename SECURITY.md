# Security Policy

This policy applies to every repository in the Cacti organization that does
not have its own `SECURITY.md`. A repository's own policy takes precedence.

## Supported Versions

Security fixes for Cacti core are maintained on the active development and
maintenance branches below. Older release series are end of life and do not
receive security updates.

| Version | Branch | Supported | Notes |
| --- | --- | --- | --- |
| 1.3.x (dev) | `develop` | :white_check_mark: | Active development branch |
| 1.2.x | `1.2.x` | :white_check_mark: | Current stable maintenance branch |
| 1.1.x | - | :x: | End of life |
| 1.0.x | - | :x: | End of life |
| < 1.0 | - | :x: | End of life |

For Spine and the plugins, state the version or branch you tested in the
report.

## Reporting a Vulnerability

Report vulnerabilities privately, in the repository the affected code lives in:

- Use GitHub Private Vulnerability Reporting from that repository's
  **Security** tab (**Report a vulnerability**), or
- email `developers@cacti.net` if private reporting is not enabled on that
  repository.

Do not open public GitHub issues or pull requests for undisclosed security
vulnerabilities. Report vulnerabilities in plugins maintained outside the
`Cacti` GitHub organization directly to their maintainers.

To help maintainers triage quickly, include:

- Affected repository and version or branch
- Affected file, endpoint, or component
- Expected security impact and required authentication or realm privileges
- Minimal reproduction steps or proof of concept (PoC)

We remove PoCs from published advisories where possible and will notify
reporters when doing so.

## Disclosure and Embargo Policy

- **Initial Response:** We aim to acknowledge new reports within a few days
  (typically within 5 business days).
- **Coordinated Disclosure:** Keep vulnerability details confidential until
  fixes have landed on supported branches and a coordinated advisory
  publication date is agreed.
- **Embargo Window:** We follow a standard 90-day coordinated disclosure window
  from the initial report, extendable by mutual agreement for complex fixes or
  release packaging.
- **Credit and CVEs:** Reporter credit is preserved in published advisories
  unless anonymity is requested. CVE assignment is coordinated through GitHub
  Security Advisories where applicable.

---

Copyright (c) 2004-2026 - The Cacti Group, Inc.
