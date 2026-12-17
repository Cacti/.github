# Plugin release checks (`plugin-release-checks.yml`)

`.github/workflows/plugin-release-checks.yml` checks a plugin's release
metadata on every pull request, and again when a release is published or a
tag is pushed. It reads the plugin through git at one commit and never runs
its code. The checks live in `scripts/plugin_release.py`.

By default the workflow is advisory: it writes the job summary, annotates the
files, and keeps one pull request comment up to date, but it does not fail.
With `mode: blocking`, an error fails the check.

## What it checks

### INFO and PHP floors (every pull request)

- `version` must parse as a version such as `1.2` or `1.2.3`.
- `compat` must be present and parse. It may name a released Cacti version, or
  the next unreleased version on an active line: the next patch on the latest
  release's line (1.2.32 while 1.2.31 is the latest release, which the 1.2.x
  branch becomes) or the first release of the next line (1.3.0, from develop).
  The second case is reported as a notice that the plugin installs only once
  that release is out. A compat beyond those fails, because Cacti refuses to
  install the plugin. The release list comes from the GitHub API with the
  workflow token. If the API cannot be read, the pinned list in the script is
  used and the run says so with a warning.
- A compat with operators, which only Cacti 1.3 reads, gets a warning: Cacti
  1.2.x compares compat as a plain version and misreads the operators, so
  for example `>=1.2.32` compares lower than every 1.2.x release.
- Every PHP floor the plugin states is collected: an `INFO` comment, `composer.json`
  `require.php`, the README ("PHP 8.2 or later", "requires ... PHP 8.2",
  "PHP 8.2+", a `| PHP | 8.2 |` table row) and the first statement in the
  CHANGELOG section of the current version. In the CHANGELOG only require,
  minimum, at least and `>=` wording counts ("Require PHP 8.2 or later"), since
  an entry such as "Fix warnings on PHP 8.4+" names the PHP it fixes; older
  sections record earlier floors. Clauses about the test suite or CI, fixes,
  deprecations and recommendations, and statements about Cacti's own PHP
  requirement, are ignored. Then:
  - stated floors that disagree with each other, or with an `INFO` `php` key, are errors;
  - a floor that `setup.php` does not enforce is an error. The check reads
    `setup.php` with comments and the contents of strings blanked, and finds
    functions by brace matching, so text in a comment or a string counts for
    nothing. A guard is a refusal that the version test controls:
    - a "below" test (`PHP_VERSION_ID < 80200`,
      `version_compare(PHP_VERSION, '8.2', '<')`, a negated `>=` test or
      `PHP_MAJOR_VERSION < 8`) as the condition of an `if` whose own block
      (not a nested one) returns false, dies, exits or throws, at the top
      level of an install or check_config hook (Cacti calls no other hook);
      in code outside any function only dying, exiting or throwing counts,
      since functions are already defined by then;
    - `return PHP_VERSION_ID >= 80200;` (or the `version_compare()` form) in
      an install or check_config hook, or in a support helper such as
      `npc_php_supported()`;
    - a helper counts only when an install or check_config
      hook refuses on its result: `if (!helper()) {`, `if (!(helper())) {`,
      `helper() === false` or `== false`, `false === helper()`, or a stored
      `$ok = helper();` tested the same way, with a block that returns
      false, dies, exits or throws; `if (helper()) { return true; }` followed
      by `return false;`; or, in check_config only, `return helper();`
      (Cacti reads that result as true or false; `$ok = helper(); return $ok;` and
      `return other() && helper();` work too; `return !helper();` is
      backwards and does not count). A bare `return;` refuses only in a
      check_config hook that also returns true.
    A helper that nothing calls, that is only called outside a hook, whose
    result is ignored, or that only gates a `require_once` as in
    `if (reportit_php_supported())`, is not a guard. Neither is a log or a
    `raise_message()` without a refusal, a refusal elsewhere in the hook, or a
    feature switch such as `if (PHP_VERSION_ID >= 80100)` or a polyfill under
    `if (PHP_VERSION_ID < 80300)`;
  - a guard that enforces a different version is an error;
  - a floor without an `INFO` `php` key is a notice. Cacti does not read the
    key, but it records the floor where tools can find it (thold declares
    `php = 8.1`).
- The PHP floor must run on the oldest Cacti that `compat` admits. Cacti 1.2.x
  has no `composer.json` and its `CACTI_PHP_VERSION_MINIMUM` stays 5.4.0, so
  the bound is the newest PHP each release supports. The table in the script
  cites its source for each entry (Cacti's CHANGELOG and the PHP matrix of
  `.github/workflows/syntax.yml` at the release tags): PHP 8.0 from 1.2.17,
  8.1 from 1.2.22, 8.2 from 1.2.23, 8.3 from 1.2.27, 8.4 from 1.2.29, 8.5 from
  1.2.31. For example, compat 1.2.1 with a PHP 8.2 floor fails.

### Version, CHANGELOG and README (version changes and releases)

These run when a pull request changes the `INFO` version, and on every
release or tag event.

- The CHANGELOG (or the first history file with version sections) has a
  section for the new version. `--- 5.0.1 ---` and `## 5.0.1` headings are read.
- The README does not describe another current version: the "Source branch"
  row of the versions table must match `INFO`'s version and compat, and a
  phrase such as "the 3.0 development branch" must match the version.
- On a release or tag, the tag must name the `INFO` version (`v5.0.1` or `5.0.1`).
- The version must not already be tagged (`v3.0` and `3.0.0` are the same
  version). A higher release tag fails the check when the new commit descends
  from it, or when it is on the same or a lower release line; a maintenance
  branch cut from 1.0 may release 1.0.1 after 2.0, but 1.0.1 after 1.0.2
  fails. A version below every release tag also fails. Skipping a version (1.1.4 to 4.0) is
  a warning.

### Semver gate (version changes and releases)

The new version is compared with the newest release tag below it, on any
branch; a notice says so when that tag is not an ancestor of the new commit. Each
finding names the file and line that caused it; a removal names where the
removed item was defined at the previous tag, and that location is left out
of the file annotations because the file may no longer exist.

At least a minor bump is needed when the version's CHANGELOG section lists a
`feature` entry, or when the plugin adds a table or column (`CREATE TABLE`,
`db_table_create()`, `db_add_column()`, `ALTER TABLE ... ADD`), a template
under `templates/`, a realm, a setting in its `config_settings` callback, or a
hook it did not register before.

A major bump is needed when:

- `compat` or the PHP floor is raised;
- a file registered as a hook file, or a command line entry point (a file that
  includes `cli_check.php`), is deleted;
- upgrade code adds `DROP TABLE`, `DROP COLUMN`, `ALTER TABLE ... DROP`,
  `RENAME TABLE|COLUMN|TO` or a `CHANGE` that gives a column a new name.
  Uninstall functions, drops of a table the schema still creates, and lines
  moved unchanged from elsewhere are not counted;
- a realm is removed (no file in common with any realm after the change; Cacti
  matches realms by file). A realm whose display name changes is reported as a
  notice, since its permissions carry over;
- a template is removed or renamed;
- a setting is removed;
- the `INFO` version was set higher between the previous release and this one
  and then lowered, for example a release prepared as 3.0 and published as 2.2.

Behaviour changes that leave no structural trace, such as tightening which
paths a map may include, cannot be detected. Nor can a feature filed under an
`issue#` entry. Maintainers stay responsible for those.

### Overrides

A maintainer can accept a smaller bump in any of these ways. Each is shown in
the report.

- a pull request label starting with `semver-override`;
- a commit trailer between the previous release and the new commit:
  `Semver-Override: <reason>`;
- a line in the version's CHANGELOG section: `semver-override: <reason>`.

With an override, the gate's findings become notices, and each accepted
override is reported as a warning so the comment or release issue shows it.

In `blocking` mode only sources a maintainer controls count, since any
contributor can write a commit trailer or a CHANGELOG line:

- on a pull request, the `semver-override` label (it needs triage access);
- on a release or tag push, the label of the merged pull request that
  brought in the tagged commit (read through the API), or a
  `Semver-Override: <reason>` trailer in the message of an annotated tag
  (`git tag -a`).

Commit trailers, including the tagged commit's, CHANGELOG lines and
lightweight tags are listed as not applied. In `advisory` mode all of them
apply.

### Published releases

On a `release: published` or tag push event the release is already out, so
the report job opens one issue, titled `Release checks for <tag>`, when there is
an error or a warning, or updates it if it is still open. In `blocking` mode the
check also fails.

## Jobs and permissions

The workflow declares `permissions: {}`. Its `checks` job has `contents: read`
and `pull-requests: read` (to read the labels behind a release tag),
checks out the plugin with full history and the scripts from `Cacti/.github`
at `workflow_ref`, and builds the report. The `report` job has
`contents: read`, `pull-requests: write` and `issues: write`, checks out only
the scripts, and
posts the report it receives from `checks`. It never reads the plugin
repository. Callers use `pull_request`, not `pull_request_target`. For a
pull request from a fork the token is read-only, so the comment is skipped and
the summary and annotations carry the result.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `workflow_ref` | string | required | Full `Cacti/.github` commit SHA to load the scripts from; use the commit of the `uses:` line. |
| `plugin_info` | string | `INFO` | Path of the plugin `INFO` file. |
| `mode` | string | `advisory` | `advisory` reports only; `blocking` fails the check on an error. |

## Opting in

Add this workflow to the plugin repository, replacing `<commit-sha>` with the
full SHA of the `Cacti/.github` commit to use. Dependabot's `github-actions`
ecosystem updates the `uses:` SHA but not the `workflow_ref` input: change
`workflow_ref` to the same SHA in that pull request, or the workflow keeps
running the scripts of the old commit.

```yaml
name: Release Checks

on:
  pull_request:
    branches: [develop, main]
    # labeled and unlabeled re-run the gate when a semver-override label changes.
    types: [opened, synchronize, reopened, labeled, unlabeled]
  # A published release creates its tag, so use release or a tag push, not both.
  release:
    types: [published]

permissions: {}

jobs:
  release-checks:
    uses: Cacti/.github/.github/workflows/plugin-release-checks.yml@<commit-sha> # main
    permissions:
      contents: read
      pull-requests: write
      issues: write
    with:
      workflow_ref: <commit-sha>
      # mode: blocking
```

To run the checks locally on a checkout, at a tag:

```sh
python3 -m scripts.plugin_release lint --plugin ../plugin_syslog --ref v5.0.1 --tag v5.0.1
python3 -m scripts.plugin_release semver --plugin ../plugin_syslog --ref v5.0.1 --tag v5.0.1
```

## Tests

`tests/plugin-release-checks.sh` checks the workflow's permissions, pins and
input validation, and runs `tests/python/test_plugin_release.py`. The Python
fixtures in `tests/fixtures/plugin-release` are trimmed copies of real plugin
files; each failing fixture has a corrected twin that must pass.
