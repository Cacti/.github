# AI security review (`ai-security-review.yml`)

This reusable workflow runs the prompt-driven security review from `Cacti/cacti` in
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
- fences every untrusted input (diff, titles, bodies) as data
  in the prompt;
- pins every action by commit SHA, keeps no token in `.git/config`, and passes
  the API key only to the step that calls the model.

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

## Caller example

Pass the secret by name, not with `secrets: inherit`, so the workflow gets
only the key.

```yaml
name: AI security review

on:
  pull_request:
    types: [opened, synchronize, reopened, ready_for_review]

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
```

`tests/ai-security-review.sh` checks the workflow and runs the Python tests for the review scripts.
