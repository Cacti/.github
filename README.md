# .github

Shared GitHub Actions workflows and composite actions for Cacti repositories.

- Reusable workflows live in `.github/workflows/` and composite actions in
  `actions/<name>/action.yml`.
- Each one is documented in `docs/<name>.md`, with its inputs and a caller
  example. `docs/actions.md` covers the composite actions.
- Checks for the workflows live in `tests/<name>.sh`; the Workflow Checks
  workflow runs them with actionlint, zizmor and ShellCheck.
  `tests/conventions.sh` fails when a workflow other than
  `workflow-checks.yml` lacks its `docs/<name>.md` or `tests/<name>.sh`, or
  an action lacks a section in `docs/actions.md`.
- Python scripts that workflows run live in the `scripts/` package and model
  prompts in `prompts/`. Workflows check both out from `Cacti/.github` at the
  caller's pinned commit; the scripts' tests live in `tests/python/`.

Call a shared workflow or action at a full commit SHA, not at a branch, so a
change here reaches a repository only when that repository updates its pin:

```yaml
uses: Cacti/.github/actions/setup-php-composer@<commit-sha> # main
```

Dependabot's `github-actions` ecosystem updates these pins in the calling
repository. `.github/dependabot.yml` here shows the pattern, including the
`directories` entry that composite actions need.

## Community health files

`CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SUPPORT.md`, `SECURITY.md`,
`.github/PULL_REQUEST_TEMPLATE.md` and `.github/ISSUE_TEMPLATE/config.yml` are
the defaults for every Cacti repository that has no file of its own;
`profile/README.md` is the organization's profile page.
