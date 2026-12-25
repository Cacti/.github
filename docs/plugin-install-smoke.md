# Plugin install smoke test (`plugin-install-smoke.yml`)

`.github/workflows/plugin-install-smoke.yml` installs and enables a plugin in
a fresh Cacti, so a compat or PHP floor that the plugin cannot meet fails end
to end. It is opt in: a plugin calls it, typically on release pull requests
or by hand, since each run installs Cacti twice.

The `plan` job reads `INFO` with `scripts/plugin_release.py matrix` and
returns up to two entries, both on the plugin's PHP floor (the `INFO` `php`
key, else the stated floor, else the `setup.php` guard, else `fallback_php`):

- the oldest Cacti that `compat` admits, from its `release/<version>` tag, or
  from the `1.2.x` or `develop` branch when compat names the next unreleased
  version on that line;
- the latest Cacti release, unless compat names the next unreleased version:
  every released Cacti refuses such a plugin, so the branch is the only entry.

The `develop` entry runs on at least PHP 8.3, the minimum that Cacti 1.3
requires, even when the plugin's floor is lower.

An entry that cannot run fails with the reason: a compat older than Cacti
1.2.0, which has no command line installer, or a compat beyond the next
release.

Each `install` entry starts MariaDB 11.8, checks out Cacti and the plugin,
installs PHP with the shared `setup-php-composer` action, creates the database
with `setup-cacti-database` and installs Cacti with `install-cacti`. It then
runs `scripts/plugin_install_smoke.php`, which installs and enables the plugin
through Cacti's own plugin API (`api_plugin_install()` and
`api_plugin_enable()`, present in every 1.2.x release; `cli/plugin_manage.php`
only appeared in 1.2.21). The step fails when Cacti refuses the plugin, when
its install function fails, or when it is not left enabled. Last, the job
fails on `FATAL:` or PHP fatal or parse errors that Cacti logged after
installation.

The workflow declares `permissions: {}` and both jobs have `contents: read`.
The plugin's install code runs, as in the plugin integration tests, so
callers use `pull_request`, not `pull_request_target`.

## Inputs

| Input | Type | Default | Description |
| --- | --- | --- | --- |
| `workflow_ref` | string | required | Full `Cacti/.github` commit SHA to load the scripts from; use the commit of the `uses:` line. |
| `plugin_dir` | string | required | Directory name of the plugin under `plugins/`. |
| `fallback_php` | string | `8.2` | PHP version when the plugin states no floor. |
| `extra_php_extensions` | string | `''` | Comma-separated PHP extensions added to the base set. |
| `required_plugins` | string | `''` | Space-separated `name@ref` list of plugins installed first. |

## Opting in

```yaml
name: Install Smoke Test

on:
  pull_request:
    branches: [develop, main]
    paths: [INFO, setup.php, composer.json]
  workflow_dispatch:

permissions: {}

jobs:
  install-smoke:
    uses: Cacti/.github/.github/workflows/plugin-install-smoke.yml@<commit-sha> # main
    permissions:
      contents: read
    with:
      workflow_ref: <commit-sha>
      plugin_dir: syslog
```

## Tests

`tests/plugin-install-smoke.sh` checks the workflow's permissions, pins and
input validation. The matrix itself is tested in
`tests/python/test_plugin_release.py`.
