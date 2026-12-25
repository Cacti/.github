# Plugin integration tests (`plugin-ci.yml`)

`.github/workflows/plugin-ci.yml` installs Cacti and a plugin on a GitHub-hosted
Ubuntu runner with a MariaDB service, runs the plugin's tests and one Cacti
poller cycle, and checks the Cacti log. It has two jobs, each with one
entry per PHP version in `php_versions`, and an opt-in
[dotfile check](#dotfile-check).

`fast-checks` ("Fast checks PHP <version>") needs no database or installed
Cacti, so it finishes in about a minute:

1. Validate the inputs it uses.
2. Check out the calling repository at `cacti/plugins/<plugin_dir>`; with
   `stub_check_files`, also `Cacti/cacti` at `cacti_ref` and the plugin
   harness from `tools_ref`.
3. Install PHP without a coverage driver.
4. Run `php -l` on every plugin PHP file, and check `stub_check_files`
   against the Cacti source.

`plugin-tests` ("PHP <version>") waits for `fast-checks`. If any fast check
failed, every `plugin-tests` job fails at its first step instead of
installing Cacti. It fails rather than being skipped because GitHub counts a
skipped job as passed for a required status check. Otherwise it runs these
steps in order:

1. Validate the inputs.
2. Check out `Cacti/cacti` at `cacti_ref`, the calling repository at
   `cacti/plugins/<plugin_dir>`, any `required_plugins`, and the shared test
   tooling from `Cacti/cacti` at `tools_ref`.
3. Install PHP with Composer 2.10.3 and the `coverage_driver` (`setup-php-composer`), and the packages
   `snmp snmpd rrdtool fping gettext`, then start `snmpd`.
4. Create the database from `cacti.sql` (`setup-cacti-database`), install the
   locked Cacti fixture and Pest harness with the `setup-plugin-dependencies`
   action from `tools_ref`, install Cacti (`install-cacti`), then the required
   plugins and the plugin through the CLI. `pre_install_commands` runs just
   before the plugin is installed and `post_install_commands` just after.
5. Run `plugin_checks` if set.
6. Generate core function stubs (`CACTI_STUBS`).
7. Serve Cacti with PHP's built-in server, with `PHP_CLI_SERVER_WORKERS=4`
   so concurrent requests do not queue, for end-to-end tests and export the
   `CACTI_E2E_*` variables (and `<e2e_prefix>_E2E_*` if set). The server
   rewrites `url_path` to `/` unless `keep_url_path` is set.
8. Run `test_command`. On pull requests, merge any `extra_coverage` reports into
   the Clover report, require `coverage_threshold` percent of the changed PHP
   lines to be covered, then upload `coverage/`.
9. With `install_core_dev`, run the `core_dev_tools` (Cacti's lint, php-cs-fixer
   and PHPStan level 6 by default) on the plugin.
10. Run the poller as the web user if `run_poller` is set, wait up to
    `poller_wait_seconds` for background processes of the web user to exit, and
    fail when a log line written after installation matches `log_error_pattern`
    and not `log_exclude_pattern`.

## Permissions and pinning

The workflow declares `permissions: contents: read` and uses no secrets. Every
action is pinned to a commit SHA, the MariaDB image is pinned by digest, and no
checkout keeps the token in `.git/config`. `tools_ref` must be a full commit
SHA, so the scripts the workflow runs cannot change under a caller that pinned
it. The calling workflow should also declare `permissions: contents: read`.

PHP setup, the database and the Cacti install use the composite actions in
`actions/` (see `docs/actions.md`), pinned by commit SHA like any other action.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `plugin_dir` | string | required | Plugin directory name under `plugins/`. |
| `tools_ref` | string | required | Full 40-character `Cacti/cacti` commit SHA to load the plugin harness and dependency action from. |
| `cacti_ref` | string | `1.2.x` | `Cacti/cacti` branch, tag or commit to install. |
| `php_versions` | string | `["8.2", "8.3", "8.4", "8.5", "8.6"]` | JSON list of PHP versions. A `develop` `cacti_ref` needs PHP 8.3 or later. |
| `install_core_dev` | boolean | `false` | Install Cacti's development tools from the core lock and run the `core_dev_tools` on the plugin. Use with a `develop` fixture. |
| `core_dev_tools` | string | `lint php-cs-fixer phpstan` | With `install_core_dev`, the tools to run, space-separated: `lint`, `php-cs-fixer` and `phpstan`. An empty value runs none and keeps the tools installed, for example for Pest. |
| `coverage_driver` | string | `xdebug` | Coverage driver for the tests: `xdebug`, `pcov`, or `auto`. `auto` uses Xdebug when the changed-line gate runs (a `pull_request` event with `coverage_threshold` above 0) and pcov otherwise. pcov is faster. It gets `pcov.directory` set to the plugin directory, because by default it would collect only Cacti's `lib/`. pcov builds for new PHP versions can lag behind Xdebug's, so check that every version in `php_versions` works before choosing `pcov` or `auto`. Its line counts can differ slightly from Xdebug's, which is why `auto` keeps Xdebug for the gate. |
| `keep_url_path` | boolean | `false` | Keep the `url_path` that the installer wrote, for example `/cacti/`, instead of rewriting it to `/`. The built-in server still serves Cacti at `/`, so use it for tests that serve Cacti under that path themselves. |
| `test_command` | string | Pest with the plugin's `phpunit.xml` | Run from the Cacti directory. It writes Clover coverage to `$CACTI_COVERAGE_CLOVER`. `BASE_REF` holds the commit that the pull request is merged into. |
| `coverage_threshold` | number | `100` | Minimum percentage of changed PHP lines a pull request must cover. |
| `extra_coverage` | string | `''` | Newline-separated Clover files or globs, relative to the plugin directory, merged into the coverage report that the changed-line gate reads. Counts of a line that appears in more than one report are added. A pattern that matches no file fails the gate; the gate runs on pull requests only. |
| `coverage_unmeasured` | string | `''` | Newline-separated plugin files a unit process cannot load, exempt from the coverage report. Merged with `.github/coverage-unmeasured.txt` when the plugin has one; see [Unmeasured files](#unmeasured-files). |
| `e2e_prefix` | string | `''` | Also export `CACTI_E2E_*` as `<prefix>_E2E_*`, for example `MAINT`. |
| `stub_check_files` | string | `''` | Newline-separated plugin files of hand-written core stubs to check against the Cacti source at `cacti_ref`, in the fast checks. |
| `plugin_checks` | string | `''` | Shell commands run in the plugin directory after it is installed, before the tests. `BASE_REF` holds the commit that the pull request is merged into. |
| `pre_install_commands` | string | `''` | Shell commands run in the plugin directory before the plugin is installed, after the required plugins. `BASE_REF` holds the commit that the pull request is merged into. |
| `post_install_commands` | string | `''` | Shell commands run in the plugin directory right after the plugin is installed, for example to remove what `pre_install_commands` created. `BASE_REF` holds the commit that the pull request is merged into. |
| `run_poller` | boolean | `true` | Run one forced poller cycle after the tests. |
| `log_error_pattern` | string | `FATAL:\|ERROR:\|WARNING:\|PHP [A-Z_]*(ERROR\|WARNING\|PARSE) in +Plugin \|DISABLING PLUGIN` | Extended regular expression that fails the job when it matches a log line written after installation. The last two alternatives match PHP errors and warnings raised in plugin files, and the line Cacti writes when it disables a plugin after one. |
| `log_exclude_pattern` | string | `''` | Extended regular expression for lines that `log_error_pattern` matches but that are expected. Empty excludes nothing. Keep it specific: it hides every matching line. It is rejected when it matches an empty line; separate alternatives with `\|`. |
| `poller_wait_seconds` | number | `0` | Seconds, at most 1800, to wait after the poller for `php` processes of the web user, other than the built-in server, to exit before the log is shown and checked. The step fails if they are still running. `0` does not wait. |
| `extra_php_extensions` | string | `''` | Comma-separated extensions added to `intl, mysql, gd, ldap, gmp, xml, curl, json, mbstring, snmp`. |
| `extra_apt_packages` | string | `''` | Space-separated Ubuntu packages added to the base set. |
| `required_plugins` | string | `''` | Space-separated `name@ref` list, where `ref` is a branch, tag or full commit SHA. Each `Cacti/plugin_<name>` is checked out at `ref` and installed before the plugin; it gets no Composer install of its own. |
| `dotfile_check` | boolean | `false` | Run the `dotfile-check` job; see [Dotfile check](#dotfile-check). Needs `workflow_ref`. |
| `dotfile_check_allow` | string | `''` | With `dotfile_check`, newline-separated tracked files that may match an ignore rule: a path, a directory ending in `/`, or a glob in which `*` also matches `/`. `#` starts a comment. |
| `workflow_ref` | string | `''` | With `dotfile_check`, the full 40-character `Cacti/.github` commit SHA to load `scripts/check_dotfiles.py` from; use the commit of the `uses:` reference. |

## Dotfile check

With `dotfile_check: true`, a third job, `dotfile-check` ("Git dotfiles"),
runs once, beside the PHP matrix. It installs nothing and only reads the
plugin's git metadata with `scripts/check_dotfiles.py` from `workflow_ref`.
It fails when:

- a tracked file matches the plugin's own ignore rules
  (`git ls-files -ci --exclude-standard`, without the runner's global excludes
  file). Fix the rule, add a `!` negation for a placeholder such as
  `cache/index.php`, or list a file that is tracked on purpose in
  `dotfile_check_allow`;
- a top-level `tests/` or `.github/` directory ships in `git archive`, which
  builds release tarballs. Add `/tests/ export-ignore` and
  `/.github/ export-ignore` to `.gitattributes`.

An allow entry that matches nothing is reported as a note and does not fail
the job. The check is off by default, so existing callers are unchanged:

```yaml
    with:
      plugin_dir: apcupsd
      tools_ref: <cacti-sha>
      dotfile_check: true
      workflow_ref: <commit-sha>   # the same commit as the uses: line
      dotfile_check_allow: |
        vendor/lib/runtime.php     # shipped vendored library
```

## Unmeasured files

The changed-line gate fails a pull request when a changed production file is missing from the coverage report. Entry-point pages and CLI scripts cannot be loaded by a unit process, so a plugin lists them in `.github/coverage-unmeasured.txt` instead of in every caller workflow:

```text
# One path or glob per line, relative to the plugin root.
poller_thold.php
cli/*.php
setup.php  # trailing comments are allowed
```

- Blank lines and `#` comments are ignored.
- Globs (`*`, `?`, `**`) are expanded against the plugin checkout and keep regular files only; a glob that matches nothing adds nothing.
- Entries must be clean relative paths: no `..`, no leading `./`, no `//`, `/./` or trailing `/`. Any other entry, such as an absolute path or one with spaces or shell characters, fails the job. Entries are matched against file names only and are never executed. Neither the file nor `.github` may be a symbolic link.
- The entries are merged with the `coverage_unmeasured` input, which keeps working unchanged.
- The file is read from the pull request's own checkout, so changing it needs the same review as changing the caller workflow; a `CODEOWNERS` entry for it is advisable.

## Caller example

Replace `<commit-sha>` with the full SHA of the `Cacti/.github` commit to use,
and `<cacti-sha>` with the `Cacti/cacti` commit whose test tooling to load.

```yaml
name: Plugin Integration Tests

on:
  push:
    branches: [main, develop]
  pull_request:
    branches: [main, develop]

permissions:
  contents: read

concurrency:
  group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.event.pull_request.number || github.ref }}
  cancel-in-progress: ${{ github.event_name == 'pull_request' }}

jobs:
  integration-test:
    uses: Cacti/.github/.github/workflows/plugin-ci.yml@<commit-sha> # main
    with:
      plugin_dir: cycle
      tools_ref: <cacti-sha>
      plugin_checks: |
        php tests/bin/validate-manifest.php
        if [ -n "$BASE_REF" ]; then php tests/bin/check-i18n-pot.php "$BASE_REF"; fi
```

To test against more than one Cacti branch, put a matrix on the calling job:

```yaml
jobs:
  integration-test:
    strategy:
      fail-fast: false
      matrix:
        cacti: [develop, 1.2.x]
    uses: Cacti/.github/.github/workflows/plugin-ci.yml@<commit-sha> # main
    with:
      plugin_dir: reportit
      tools_ref: <cacti-sha>
      cacti_ref: ${{ matrix.cacti }}
      php_versions: '["8.3", "8.4", "8.5", "8.6"]'
      install_core_dev: ${{ matrix.cacti == 'develop' }}
```

The new inputs default to the earlier behavior, so a caller that does not set
them is unchanged. Each one is passed to the shell through `env`, never
interpolated into a script. This example sets several of them:

```yaml
    with:
      plugin_dir: flowview
      tools_ref: <cacti-sha>
      install_core_dev: true
      core_dev_tools: lint php-cs-fixer      # keep Pest, skip PHPStan
      keep_url_path: true                    # tests expect /cacti/plugins/...
      pre_install_commands: cp config.php.dist config.php
      post_install_commands: rm -f config.php
      log_exclude_pattern: 'BACKUP WARNING: Cacti Backup Plugin is Disabled by User'
      poller_wait_seconds: 120
      # The test command writes coverage/e2e.xml next to the main report.
      extra_coverage: coverage/e2e.xml
```

Check names change when a repository moves to this workflow. They take the form
`<calling job> / PHP <version>`, or `<calling job> (<matrix values>) / PHP <version>`
when the calling job has a matrix, for example `integration-test (develop) / PHP 8.4`.
Update any required status checks in branch protection at the same time.

## Tests

`tests/plugin-ci.sh` checks that `tools_ref` is required and has no default,
that the shared tooling is checked out at `tools_ref`, and runs the
"Validate inputs" step against accepted and rejected inputs, including
`core_dev_tools`, `poller_wait_seconds`, `log_exclude_pattern` and
`extra_coverage` and `coverage_driver`. It also checks the split into
`fast-checks` and `plugin-tests`, the `coverage_driver` that `auto` picks,
and the server workers. `tests/dotfile-check.sh` checks that the
`dotfile-check` job is off by default and loads its script at `workflow_ref`,
and runs `tests/python/test_check_dotfiles.py` against temporary repositories.
The Workflow Checks workflow runs both with actionlint and zizmor on every pull
request.
