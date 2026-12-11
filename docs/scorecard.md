# OpenSSF Scorecard (`scorecard.yml`)

`.github/workflows/scorecard.yml` runs `ossf/scorecard-action` on the calling
repository, publishes the results to the Scorecard API and uploads the SARIF
report to code scanning and as a workflow artifact kept for five days.

Publishing the results enables the Scorecard badge and the
`api.scorecard.dev` entry for the repository. The Scorecard API only accepts
results from a workflow that follows its
[workflow restrictions](https://github.com/ossf/scorecard-action#workflow-restrictions),
so the analysis job has no `run` steps and uses only the approved actions.
`tests/scorecard.sh` checks those rules.

The workflow is read-only except for the analysis job, which needs
`security-events: write` to upload SARIF and `id-token: write` to sign the
published results. The calling job has to grant both.

## Caller example

Scorecard runs on the default branch only, from `push` or `schedule`.
Replace `<commit-sha>` with the full SHA of the `Cacti/.github` commit to use.

```yaml
name: Scorecard

on:
  push:
    branches: [develop]
  schedule:
    - cron: '23 4 * * 2'

permissions:
  contents: read

jobs:
  scorecard:
    name: Scorecard analysis
    permissions:
      contents: read
      actions: read
      security-events: write
      id-token: write
    uses: Cacti/.github/.github/workflows/scorecard.yml@<commit-sha> # main
```

Use the repository's default branch in `branches:`. Code scanning uploads need
GitHub Advanced Security on private repositories.
