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

Call a shared workflow or action at a full commit SHA, not at a branch, so a
change here reaches a repository only when that repository updates its pin:

```yaml
uses: Cacti/.github/actions/setup-php-composer@<commit-sha> # main
```

Dependabot's `github-actions` ecosystem updates these pins in the calling
repository. `.github/dependabot.yml` here shows the pattern, including the
`directories` entry that composite actions need.
