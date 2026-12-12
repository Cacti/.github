# AI reviews (`ai-security-review.yml`, `ai-dependency-review.yml`, `ai-issue-triage.yml`)

Three reusable workflows run the prompt-driven reviews from `Cacti/cacti` in
any Cacti repository. The scripts in `scripts/` and the prompts in `prompts/`
are copies of core's `.github/scripts/` and `.github/prompts/` at the commit
named in `tests/python/test_ai_review.py`. `ai_review.py` and the three prompts
are unchanged; the other scripts carry a header that names their source and
what was adapted. The test checks the unchanged copies byte for byte. With
`CACTI_CORE_DIR` set to a Cacti clone, it also checks the recorded hashes
against that commit.

All three:

- run only when the caller's event matches (`pull_request` or `issues`) and
  skip cleanly, with a notice and a step summary, when `ANTHROPIC_API_KEY` is
  not set;
- take `workflow_ref`, a full `Cacti/.github` commit SHA, and load the scripts
  and prompts from that commit. Use the same commit as the `uses:` pin;
- take `model`, a model ID. When it is empty, the script's default applies;
- fence every untrusted input (diff, titles, bodies, release notes) as data
  in the prompt;
- pin every action by commit SHA, keep no token in `.git/config`, and pass the
  API key only to the step that calls the model.

## Security review

`ai-security-review.yml` reviews a pull request and posts one comment that
starts with a `DECISION:` line. The job fails when the decision is
`BLOCK PR`, or when the model answers without a usable review. A reply that
is cut off or has no decision line is posted as `REVIEW REQUIRED`. API
failures leave a warning and pass. The comment never includes exploit steps:
the prompt forbids them and the script drops exploit-path lines.

1. Validates the inputs.
2. Checks out the pull request base, then fetches the head as Git objects
   only. Nothing from the head is checked out or run.
3. Collects the diff, pattern matches in the changed PHP files (`vendor/`,
   `include/vendor/` and `locales/` are skipped) and the first 120 lines of
   each `hotspots` file from the base. A hotspot file must be a regular file
   inside the repository, reached without a symbolic link.
4. Runs the review and posts the comment.

Pull requests from forks and drafts are skipped. Under `pull_request`, a fork
gets no secrets anyway. Inputs: `workflow_ref`, `model`, `hotspots`
(whitespace-separated paths; default none, unlike core, which has its own
list). The job needs `contents: read`,
`pull-requests: read` and `issues: write`.

## Dependency review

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

## Issue triage

`ai-issue-triage.yml` classifies a newly opened issue and applies labels. Only
labels from the script's allowlists that already exist in the repository are
applied. For a possible security report, it adds `maintainer-attention` or
`needs-maintainer` if the repository has one. It also posts one fixed comment
that points to the repository's own private vulnerability reporting
(`https://github.com/<owner>/<repo>/security/advisories/new`) and its security
policy. It never closes or assigns an issue and never posts model-written
text. Issues from owners, members and collaborators are skipped. Unlike the
core workflow, it does not check the repository name. The job needs
`contents: read` and `issues: write`.

Enable private vulnerability reporting in the calling repository (Settings >
Code security), or the comment's reporting link leads nowhere. The security
policy link works without it, through the organization's `SECURITY.md`.

## Caller example

Pass the secret by name, not with `secrets: inherit`, so each workflow gets
only the key.

```yaml
name: AI review

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]
  issues:
    types: [opened]

permissions: {}

jobs:
  security-review:
    if: github.event_name == 'pull_request'
    permissions:
      contents: read
      pull-requests: read
      issues: write
    uses: Cacti/.github/.github/workflows/ai-security-review.yml@<commit-sha> # main
    with:
      workflow_ref: <commit-sha>
      hotspots: setup.php
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}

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

  issue-triage:
    if: github.event_name == 'issues'
    permissions:
      contents: read
      issues: write
    uses: Cacti/.github/.github/workflows/ai-issue-triage.yml@<commit-sha> # main
    with:
      workflow_ref: <commit-sha>
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

`tests/ai-review.sh` checks the workflows and runs the Python tests.
