# AI dependency review (`ai-dependency-review.yml`)

This reusable workflow runs the prompt-driven dependency review from `Cacti/cacti` in
any Cacti repository.

The scripts in `scripts/` and the prompts in `prompts/` are copies of core's
`.github/scripts/` and `.github/prompts/` at the commit named in
`tests/python/test_ai_review.py`. `ai_review.py` and the three prompts are
unchanged; the other scripts carry a header that names their source and what
was adapted. The test checks the unchanged copies byte for byte. With
`CACTI_CORE_DIR` set to a Cacti clone, it also checks the recorded hashes
against that commit. The same scripts serve `ai-security-review.yml`,
`ai-dependency-review.yml` and `ai-issue-triage.yml`; each has its own page.

This workflow:

- runs only when the caller's event matches (`pull_request`) and
  skips cleanly, with a notice and a step summary, when `ANTHROPIC_API_KEY` is
  not set;
- takes `workflow_ref`, a full `Cacti/.github` commit SHA, and loads the scripts
  and prompts from that commit. Use the same commit as the `uses:` pin;
- takes `model`, a model ID. When it is empty, the script's default applies;
- fences every untrusted input (titles, bodies, release notes) as data
  in the prompt;
- pins every action by commit SHA, keeps no token in `.git/config`, and passes
  the API key only to the step that calls the model.

`ai-dependency-review.yml` reviews a Dependabot pull request and posts or
updates one comment that starts with `VERDICT: OK`, `CHECK` or `RISKY`. It is
advisory and never fails. It runs only when Dependabot opened the pull request
and made the push. The model sees Dependabot's metadata, the release notes
from the pull request body, endoflife.date data, the base branch's
`.github/dependabot.yml` and the PHP constraint in its `composer.json`. The
job needs `contents: read` and `pull-requests: write`.

Runs that Dependabot triggers read secrets from the **Dependabot** secret
store, so `ANTHROPIC_API_KEY` must be added there, under Settings > Secrets
and variables > Dependabot, or as an organization Dependabot secret.

## Caller example

Pass the secret by name, not with `secrets: inherit`, so the workflow gets
only the key.

```yaml
name: AI dependency review

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

permissions: {}

jobs:
  dependency-review:
    if: github.event_name == 'pull_request'
    permissions:
      contents: read
      pull-requests: write
    uses: Cacti/.github/.github/workflows/ai-dependency-review.yml@<commit-sha> # main
    with:
      workflow_ref: <commit-sha>
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

`tests/ai-dependency-review.sh` checks the workflow.
