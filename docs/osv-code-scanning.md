# OSV-Scanner code scanning upload (`osv-code-scanning.yml`)

`.github/workflows/osv-code-scanning.yml` runs OSV-Scanner on the same tracked
lockfiles as [`supply-chain.yml`](supply-chain.md) and uploads the results to
code scanning as SARIF, so they show up in the repository's Security tab and
as pull request annotations.

It is a separate workflow, not an input of `supply-chain.yml`, because of how
GitHub checks the permissions of a called workflow. GitHub rejects a run at
startup when a called job asks for a permission that the caller does not
grant, even when an `if:` would skip that job. A `security-events: write` job
inside `supply-chain.yml` would therefore break every caller that grants only
`contents: read`. Here only the callers that want the upload grant it.

The job:

1. Validates `category`.
2. Checks out the repository without keeping the token in `.git/config`.
3. Lists the tracked lockfiles outside `vendor/` directories.
4. Runs `ghcr.io/google/osv-scanner:v2.7.1`, pinned by digest, with
   `--format sarif`. Found vulnerabilities do not fail this job; they are what
   it uploads. `supply-chain.yml` is the check that fails on them.
5. Uploads the SARIF file with `github/codeql-action/upload-sarif`. The
   workspace is mounted into the scanner at its own path, so the file
   locations in the SARIF match the checkout.

When no lockfile is left, or none lists any packages, nothing is uploaded
and earlier alerts stay open until they are dismissed.

The workflow declares `permissions: contents: read`; only its job adds
`security-events: write`. The job is skipped for pull requests from forks,
whose token cannot write security events. Code scanning on a private
repository needs GitHub Advanced Security.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `category` | string | `osv-scanner` | Code scanning category for the results. |

## Caller example

Replace `<commit-sha>` with the full SHA of the `Cacti/.github` commit to use.
The caller job must grant `security-events: write`.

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

jobs:
  supply-chain:
    name: Dependency checks
    uses: Cacti/.github/.github/workflows/supply-chain.yml@<commit-sha> # main

  osv-code-scanning:
    name: OSV-Scanner code scanning
    permissions:
      contents: read
      security-events: write
    uses: Cacti/.github/.github/workflows/osv-code-scanning.yml@<commit-sha> # main
```

## Tests

`tests/osv-code-scanning.sh` checks the permissions, the SHA and digest pins,
the fork pull request guard and the category, and runs the "Validate inputs"
step against accepted and rejected values.
