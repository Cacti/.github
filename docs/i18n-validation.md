# Translation checks (`i18n-validation.yml`)

`.github/workflows/i18n-validation.yml` checks the gettext catalogs and template
that a change touches. It is a port of `reusable-i18n-validation.yml` from
`Cacti/cacti` with the same inputs and checks, with stricter inputs:

- `tools_ref` is required and must be a full 40-character commit SHA.
- `po_glob` and `pot_path` must be relative paths without `..`, made of
  letters, digits, `_`, `.`, `-`, `/` and (for `po_glob`) `*`. Bracket globs,
  pathspec magic and a leading `./` are rejected, and `pot_path` must end in
  `.pot`.
- `base_ref` must be a commit SHA or a plain ref such as `origin/develop`;
  revision expressions such as `HEAD~1` are rejected.

The job:

1. Validates the inputs. `tools_ref` must be a full 40-character commit SHA.
2. Checks out the calling repository with full history, and the three shared
   scripts (`audit_po.py`, `audit_pot.py`, `run_msgcheck.py`) from `Cacti/cacti`
   at `tools_ref`. A repository's own `tests/tools/` copies take precedence.
3. Installs gettext, and msgcheck, polib and pyenchant at exact versions with
   pip hash checking.
4. Finds the `.po` files and the template changed since `base_ref`, the pull
   request base, or the commit before a push. The list is NUL-delimited, so a
   file name with spaces reaches each tool as one argument.
5. For changed catalogs, runs `msgfmt -c`, msgcheck and `audit_po.py` on the
   changed entries (`run_po_audit`). For a changed template, runs
   `audit_pot.py` (`run_pot_audit`).

The workflow declares `permissions: contents: read`, uses no secrets, pins every
action by commit SHA and does not keep the token in `.git/config`.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `tools_ref` | string | required | Full `Cacti/cacti` commit SHA to load the shared scripts from. |
| `po_glob` | string | `locales/po/*.po` | Pathspec for the catalogs to check. |
| `pot_path` | string | `locales/po/cacti.pot` | Path to the gettext template. |
| `base_ref` | string | `''` | Base commit or ref to compare against; by default the pull request base or the commit before a push. |
| `run_po_audit` | boolean | `true` | Check changed `.po` files. |
| `run_pot_audit` | boolean | `true` | Check changed template entries. |

## Caller example

Replace `<commit-sha>` with the full SHA of the `Cacti/.github` commit to use,
and `<cacti-sha>` with the `Cacti/cacti` commit whose scripts to load.

```yaml
name: i18n Validation

on:
  push:
    branches: [main, develop]
    paths:
      - 'locales/po/*.po'
      - 'locales/po/*.pot'
      - '.github/workflows/i18n-validation.yml'
  pull_request:
    paths:
      - 'locales/po/*.po'
      - 'locales/po/*.pot'
      - '.github/workflows/i18n-validation.yml'

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  validate-i18n:
    name: Validate Translations and POT Template
    uses: Cacti/.github/.github/workflows/i18n-validation.yml@<commit-sha> # main
    with:
      tools_ref: <cacti-sha>
```

## Tests

`tests/i18n-validation.sh` checks that `tools_ref` is required and has no
default, that the scripts are checked out at `tools_ref`, and runs the
"Validate inputs" step against accepted and rejected inputs. It also runs the
step that lists the changed files, and the `msgfmt` step, in a scratch
repository with a catalog named `pt BR.po`, to check that the name reaches
`msgfmt` and `audit_po.py` as one argument.
