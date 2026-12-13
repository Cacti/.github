# Dependency checks (`supply-chain.yml`)

`.github/workflows/supply-chain.yml` checks a repository's locked
dependencies against published advisories. Each check runs only when the
repository tracks the matching lockfile, so one caller works for PHP, npm and
mixed repositories.

| Step | Runs when | Fails when |
| --- | --- | --- |
| Dependency review (`actions/dependency-review-action`) | the event is `pull_request` | the pull request adds a dependency with an advisory at or above `fail_on_severity` |
| `composer audit --locked` | a `composer.lock` is tracked | any `composer.lock` has an advisory not in `audit_ignore` or the repository's own `audit.ignore` |
| `npm audit --package-lock-only` | a `package-lock.json` is tracked | any `package-lock.json` has an advisory at or above `fail_on_severity` |
| OSV-Scanner (`scan source`) | any lockfile OSV-Scanner reads is tracked, including `pnpm-lock.yaml`, `yarn.lock` and `go.mod` | OSV-Scanner reports a vulnerability |

Every tracked lockfile is checked, not only the root one, including lockfiles
listed in `.gitignore`. Lockfiles under a `vendor/` directory are skipped:
a committed vendor tree carries its packages' own development lockfiles.

Composer and npm audit run on a copy of each lockfile, so nothing in the
checkout is installed or executed. The Composer audit takes only
`config.audit.ignore` from `composer.json`; other settings, such as
`repositories`, do not change what it checks. Composer runs with
`--no-plugins --no-scripts` and reports abandoned packages without failing on
them.

Composer, npm and OSV-Scanner run from container images pinned by digest:
`composer:2.10.3`, `node:24.24.0-alpine` and `ghcr.io/google/osv-scanner:v2.7.1`.
The OSV-Scanner image is used directly because `google/osv-scanner-action`
pulls its image by tag. OSV-Scanner writes its findings as a Markdown table,
both to the log and to the job summary.

To see the OSV-Scanner findings in code scanning as well, also call
[`osv-code-scanning.yml`](osv-code-scanning.md). It is a separate workflow
because it needs `security-events: write`.

The workflow declares `permissions: contents: read`, uses no secrets, pins
every action by commit SHA and does not keep the token in `.git/config`.
Dependency review needs the dependency graph, which is on by default for
public repositories.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `fail_on_severity` | string | `high` | Lowest severity that fails dependency review and npm audit: `low`, `moderate`, `high` or `critical`. |
| `audit_ignore` | string | `''` | Composer advisories to ignore, one per line as `<advisory ID> <reason>`. |

`audit_ignore` takes GHSA, PKSA and CVE identifiers, and every entry needs a
reason so the exception explains itself in the caller's workflow file:

```yaml
    with:
      audit_ignore: |
        GHSA-xxxx-xxxx-xxxx Only reachable when SAML login is enabled; update tracked in #1234
```

To ignore an OSV-Scanner result, add an `osv-scanner.toml` next to the
lockfile with an `[[IgnoredVulns]]` entry and a `reason`.

## Caller example

Replace `<commit-sha>` with the full SHA of the `Cacti/.github` commit to use.

```yaml
name: Supply Chain

on:
  push:
    branches: [main, develop]
  pull_request:
  schedule:
    - cron: '17 5 * * 1'

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  supply-chain:
    name: Dependency checks
    uses: Cacti/.github/.github/workflows/supply-chain.yml@<commit-sha> # main
```

The weekly schedule catches advisories published after a lockfile last
changed.

## Tests

`tests/supply-chain.sh` checks the permissions, the SHA and digest pins, that
dependency review uses `fail_on_severity`, and runs the "Validate inputs" step
against accepted and rejected inputs.
