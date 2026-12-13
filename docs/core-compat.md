# Core compatibility (`core-compat.yml`)

`.github/workflows/core-compat.yml` checks the Cacti core functions that a
plugin pull request calls on its changed lines against every core branch inside
the plugin's `compat` range. It runs only on `pull_request` events.

The job runs these steps in order:

1. Validate the inputs.
2. Check out the pull request head of the plugin, and `scripts/` and `prompts/`
   from `Cacti/.github` at `workflow_ref`.
3. List the global functions of Cacti core (`scripts/core_functions.py`). It
   fetches each branch shallowly with a sparse checkout of `lib/`, `include/`
   and the root files, and records each function's parameters:

   | Branch | Fetched as |
   | --- | --- |
   | `release/1.2.31` | tag `release/1.2.31`, which must resolve to `1e8eaca26b84b128c39ce8cc8ece42d7ff76aac1` |
   | `1.2.x` | branch head |
   | `develop` | branch head |

   Class methods, closures, namespaced functions and the third-party code
   under `include/vendor/` and `include/js/` are skipped. Functions of the
   root files are listed with their file, but the check ignores them: they
   exist only while that core page runs, so a plugin cannot call them.
4. Diff the pull request's `*.php` and `*.inc` files with `--text`, so a
   `.gitattributes` in the pull request cannot hide them as binary, and run the
   deterministic check (`scripts/core_compat.py check`). The check fails rather
   than pass when the diff still shows a PHP file as binary, or has a malformed
   hunk or file header. A branch is in range when its version
   satisfies the `compat` value of the plugin's `INFO` file: space-separated
   constraints with an optional `<`, `<=`, `>`, `>=` or `=`, as develop's
   `plugin_valid_version_range()` reads them. A bare version means `>=`, which
   is also how 1.2.x reads it. Without an `INFO` file or a `compat` value, or
   with one that cannot be read, every branch is checked and the report says
   so. Each changed file is tokenized whole at the pull request head, so a
   change inside a string, comment or inline HTML is not mistaken for code.
   Code in files with other extensions, such as `.phtml` or `.tpl`, is not
   checked. For every call on an added line to a function in core's `lib/` or
   `include/` on some branch, it reports a hit when the function:
   - is missing on a branch in range (`undefined`);
   - does not accept the call's argument count on a branch in range (`arity`);
   - has a parameter at different positions on different branches in range,
     at a position the call reaches (`signature`), as `cacti_exec()` does:
     `$timeout` is the fourth parameter on `release/1.2.31` and the fifth on
     `1.2.x`. A parameter that is only renamed is not reported.
5. Ask the model about the borderline hits only (`scripts/core_compat.py judge`
   with `prompts/core-compat.md`). A hit is borderline when the file checks
   `function_exists()` or `is_callable()` for the name, the plugin defines a
   function of the same name, core defines it behind a `function_exists()`
   guard, the call goes through a callable string such as `call_user_func()`,
   or the argument count of a `signature` hit is not visible in the diff. The
   pull request content is passed in fenced `<untrusted_*>` blocks, and only
   verdicts for known hit ids are used. Without the `ANTHROPIC_API_KEY` secret,
   or if the model call fails, borderline hits are listed as not judged.
6. Report (`scripts/core_compat.py publish`): write the result to the job
   summary, annotate each hit, and create or update one pull request comment.
   A comment is created only when there are hits; an earlier comment is updated
   when they are gone. File paths from the pull request are reduced to plain
   path characters in the comment. With `blocking: true` the job fails when any
   hit stands: every hit counts except a borderline one the model judged
   `compatible`. Unjudged and `unsure` hits count, so a fork pull request,
   which gets no API key, cannot clear a hit with a guard elsewhere in the
   file. This step runs even when an earlier step fails.

## Permissions and secrets

The workflow declares `permissions: contents: read`; the job adds
`pull-requests: write` for the comment, so the calling job must grant it too.
For a pull request from a fork, GitHub gives the job a read-only token and no
secrets: the comment and the model review are skipped, and the job summary and
annotations still show the hits.

The plugin is read, never executed: nothing from the pull request is installed
or run, the diff uses `--no-ext-diff --no-textconv`, and symbolic links in the
checkout, `INFO` included, are not followed. Secret values from the
environment are removed from the comment and the summary. The API key reaches
only the judge step and the token only the report step. Every action is pinned
to a commit SHA and no checkout keeps the token in `.git/config`.
`workflow_ref` must be a full commit SHA, so the scripts and prompt cannot
change under a caller that pinned the workflow.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `workflow_ref` | string | required | Full `Cacti/.github` commit SHA to load the scripts and prompt from; use the commit of the `uses:` line. |
| `plugin_info` | string | `INFO` | Path of the plugin `INFO` file. |
| `blocking` | boolean | `false` | Fail the job when a hit stands. |
| `model` | string | `claude-opus-5-5` | Model that judges the borderline hits. |

| Secret | Required | Description |
| --- | --- | --- |
| `ANTHROPIC_API_KEY` | no | Model API key for the borderline review. |

## Caller example

Replace `<commit-sha>` with the full SHA of the `Cacti/.github` commit to use.
Pass the secret explicitly rather than with `secrets: inherit`.

```yaml
name: Core Compatibility

on:
  pull_request:

permissions:
  contents: read

jobs:
  core-compat:
    permissions:
      contents: read
      pull-requests: write
    uses: Cacti/.github/.github/workflows/core-compat.yml@<commit-sha> # main
    with:
      workflow_ref: <commit-sha>
    secrets:
      ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
```

Pull requests opened by Dependabot read Dependabot secrets, not Actions
secrets; add `ANTHROPIC_API_KEY` there too if those pull requests should get
the model review.

## Running it locally

The scripts take no file paths. Run them from a directory laid out as the
workflow lays it out: this repository as `shared`, the plugin checkout as
`plugin`, and an empty `core-compat` directory for work files. `PLUGIN_INFO`
names the INFO file inside the plugin (default `INFO`).

```sh
export PYTHONPATH=$PWD/shared
mkdir core-compat
python3 -P -m scripts.core_functions
git -C plugin -c core.quotePath=false diff --text --no-ext-diff --no-textconv --no-color \
  --src-prefix=a/ --dst-prefix=b/ origin/develop...HEAD -- '*.php' '*.inc' > core-compat/pr.diff
python3 -P -m scripts.core_compat check
```

`tests/core-compat.sh` checks the workflow and runs the Python tests in
`tests/python/test_core_compat.py`.
