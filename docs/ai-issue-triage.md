# AI issue triage (`ai-issue-triage.yml`)

This reusable workflow runs the prompt-driven issue triage from `Cacti/cacti` in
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

- runs only when the caller's event matches (`issues`) and
  skips cleanly, with a notice and a step summary, when `ANTHROPIC_API_KEY` is
  not set;
- takes `workflow_ref`, a full `Cacti/.github` commit SHA, and loads the scripts
  and prompts from that commit. Use the same commit as the `uses:` pin;
- takes `model`, a model ID. When it is empty, the script's default applies;
- fences every untrusted input (titles, bodies) as data
  in the prompt;
- pins every action by commit SHA, keeps no token in `.git/config`, and passes
  the API key only to the step that calls the model.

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

Pass the secret by name, not with `secrets: inherit`, so the workflow gets
only the key.

```yaml
name: AI issue triage

on:
  issues:
    types: [opened]

permissions: {}

jobs:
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

`tests/ai-issue-triage.sh` checks the workflow.
