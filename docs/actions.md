# Composite actions

These actions hold step sequences that Cacti, its plugins and the shared
workflows here repeat. Call them at a full commit SHA:

```yaml
- uses: Cacti/.github/actions/setup-php-composer@<commit-sha> # main
```

Each action reads its inputs through `env:` and checks the ones that reach
shell commands before using them. None of them needs a token or secrets.

## `setup-php-composer`

Installs PHP and Composer with `shivammathur/setup-php`, restores the Composer
download cache and optionally runs `composer install`. It is a port of
`.github/actions/setup-php-composer` in `Cacti/cacti` with two differences: the
Composer version is an input (default 2.10.3, where the core copy uses 2.10.2),
and `php-version` must be a `major.minor` version such as `8.4`, so values like
`8.4.5`, `latest` or `nightly` are rejected.

`shivammathur/setup-php` is pinned to a commit on its `main` branch because the
2.40.0 release predates PHP 8.6 being treated as stable. Move the pin to the
next release tag once one includes that change.

| Input | Default | Description |
| --- | --- | --- |
| `php-version` | required | PHP version such as `8.4`. |
| `composer-version` | `2.10.3` | Composer version, such as `2.10.3`. |
| `coverage` | `none` | `none`, `xdebug` or `pcov`. |
| `extensions` | `''` | Comma-separated PHP extensions. |
| `ini-values` | `''` | Comma-separated php.ini settings. |
| `dependency-mode` | `locked` | Cache namespace for the dependency contract. |
| `cache-dependency-path` | `composer.lock` | File whose content keys the download cache. |
| `install-args` | `''` | Arguments for `composer install`; empty skips the install. |
| `cache` | `'true'` | `'false'` skips the download cache. |

## `setup-cacti-database`

For a job with a MariaDB service on `127.0.0.1:3306` whose root password is
`cactiroot`. It writes `~/.my.cnf` (mode 600, password masked), creates the
`cacti` database and the `cactiuser` account for `localhost` and `127.0.0.1`,
imports `cacti.sql` and sets `path_php_binary`. It fails with an error if
`php` is not on `PATH`, rather than recording an empty PHP path, so run
`setup-php-composer` first.

| Input | Default | Description |
| --- | --- | --- |
| `cacti-directory` | `cacti` | Cacti checkout, relative to the workspace. |

A matching service definition:

```yaml
services:
  mariadb:
    image: mariadb:11.8@sha256:6422478cb8e159f080fb1d8ccf65101e26fe51385787fde7d16c3b165a331f15
    env:
      MYSQL_ROOT_PASSWORD: cactiroot
      MYSQL_DATABASE: cacti
      MYSQL_USER: cactiuser
      MYSQL_PASSWORD: cactiuser
    ports:
      - 3306:3306
    options: >-
      --health-cmd="mariadb-admin ping"
      --health-interval=10s
      --health-timeout=5s
      --health-retries=3
```

## `install-cacti`

Writes `include/config.php` from `config.php.dist` with `127.0.0.1` as the
database host, runs `cli/install_cacti.php` as root and records the size of
`log/cacti.log` afterwards, so a later step can check only what was logged after
installation. Run it after `setup-cacti-database` and after Composer has
installed Cacti's dependencies. It fails with an error if `php` is not on
`PATH`.

| Input | Default | Description |
| --- | --- | --- |
| `cacti-directory` | `cacti` | Cacti checkout, relative to the workspace. |

| Output | Description |
| --- | --- |
| `log-offset-file` | File holding the byte size of `log/cacti.log` after installation. |

## Bumping the internal action pins

`plugin-ci.yml` calls these actions as
`Cacti/.github/actions/<name>@<sha>`, not as `./actions/<name>`. A workflow
called from another repository resolves a relative `uses:` path in the
caller's checkout, so a relative path would look for the actions in the
plugin. A caller that pins `plugin-ci.yml` at a commit therefore gets the
actions at the commit written inside it, which can be older.

A change to `actions/` reaches `plugin-ci.yml` only through a follow-up pull
request, because the pin must name a commit that is already on `main`:

1. Merge the change to `actions/`.
2. In a new pull request, set every `Cacti/.github/actions/...@<sha>` in
   `.github/workflows/` to the merge commit, with a `# main <date>` comment.
3. Callers pick it up when they move their own `plugin-ci.yml` pin.

`tests/action-pins.sh` fails when the pins differ from each other, are not
full SHAs, name a commit that is not on `main` (the pull request base in
CI), or name an action that does not exist at that commit. It warns, but
does not fail, while `actions/` has changed since the pinned commit.

## Tests

`tests/actions.sh` runs each action's input check against accepted and rejected
values, and checks that `setup-cacti-database` and `install-cacti` fail with a
clear error when `php` is not on `PATH`.
