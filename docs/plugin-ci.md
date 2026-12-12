# Plugin integration tests (`plugin-ci.yml`)

`.github/workflows/plugin-ci.yml` installs Cacti and a plugin on a GitHub-hosted
Ubuntu runner with a MariaDB service, runs the plugin's tests and one Cacti
poller cycle, and checks the Cacti log. It runs one job per PHP version.

The job runs these steps in order:

1. Validate the inputs.
2. Check out `Cacti/cacti` at `cacti_ref`, the calling repository at
   `cacti/plugins/<plugin_dir>`, any `required_plugins`, and the shared test
   tooling from `Cacti/cacti` at `tools_ref`.
3. Install PHP with Composer 2.10.3 and Xdebug (`setup-php-composer`), and the packages
   `snmp snmpd rrdtool fping gettext`, then start `snmpd`.
4. Create the database from `cacti.sql` (`setup-cacti-database`), install the
   locked Cacti fixture and Pest harness with the `setup-plugin-dependencies`
   action from `tools_ref`, install Cacti (`install-cacti`), then the required
   plugins and the plugin through the CLI.
5. Run `php -l` on every plugin PHP file, then `plugin_checks` if set.
6. Generate core function stubs (`CACTI_STUBS`) and check `stub_check_files`.
7. Serve Cacti with PHP's built-in server for end-to-end tests and export the
   `CACTI_E2E_*` variables (and `<e2e_prefix>_E2E_*` if set).
8. Run `test_command`. On pull requests, require `coverage_threshold` percent
   of the changed PHP lines to be covered, then upload `coverage/`.
9. With `install_core_dev`, run Cacti's lint, php-cs-fixer and PHPStan level 6
   on the plugin.
10. Run the poller as the web user if `run_poller` is set, and fail when a log
    line written after installation matches `log_error_pattern`.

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
| `install_core_dev` | boolean | `false` | Install Cacti's development tools from the core lock and run lint, php-cs-fixer and PHPStan on the plugin. Use with a `develop` fixture. |
| `test_command` | string | Pest with the plugin's `phpunit.xml` | Run from the Cacti directory. It writes Clover coverage to `$CACTI_COVERAGE_CLOVER`. |
| `coverage_threshold` | number | `100` | Minimum percentage of changed PHP lines a pull request must cover. |
| `coverage_unmeasured` | string | `''` | Newline-separated plugin files a unit process cannot load, exempt from the coverage report. |
| `e2e_prefix` | string | `''` | Also export `CACTI_E2E_*` as `<prefix>_E2E_*`, for example `MAINT`. |
| `stub_check_files` | string | `''` | Newline-separated plugin files of hand-written core stubs to check against the installed Cacti. |
| `plugin_checks` | string | `''` | Shell commands run in the plugin directory after it is installed, before the tests. `BASE_REF` holds the pull request base SHA. |
| `run_poller` | boolean | `true` | Run one forced poller cycle after the tests. |
| `log_error_pattern` | string | `FATAL:\|ERROR:\|WARNING:` | Extended regular expression that fails the job when it matches a log line written after installation. |
| `extra_php_extensions` | string | `''` | Comma-separated extensions added to `intl, mysql, gd, ldap, gmp, xml, curl, json, mbstring, snmp`. |
| `extra_apt_packages` | string | `''` | Space-separated Ubuntu packages added to the base set. |
| `required_plugins` | string | `''` | Space-separated `name@ref` list, where `ref` is a branch, tag or full commit SHA. Each `Cacti/plugin_<name>` is checked out at `ref` and installed before the plugin; it gets no Composer install of its own. |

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

Check names change when a repository moves to this workflow. They take the form
`<calling job> / PHP <version>`, or `<calling job> (<matrix values>) / PHP <version>`
when the calling job has a matrix, for example `integration-test (develop) / PHP 8.4`.
Update any required status checks in branch protection at the same time.

## Tests

`tests/plugin-ci.sh` checks that `tools_ref` is required and has no default,
that the shared tooling is checked out at `tools_ref`, and runs the
"Validate inputs" step against accepted and rejected inputs. The Workflow
Checks workflow runs it with actionlint and zizmor on every pull request.
