# Contributing to Cacti

This applies to every repository in the Cacti organization that does not have
its own `CONTRIBUTING.md`. A repository's own guide, and the checks its CI
runs, take precedence.

## Security issues

Do not open a public issue or pull request for an undisclosed vulnerability.
Follow [SECURITY.md](https://github.com/Cacti/.github/blob/main/SECURITY.md).

## Issues and branches

- Search the existing issues before opening one. When a pull request fixes or
  implements an issue, reference it in the description, for example
  `Fixes #1234`.
- In Cacti core, `develop` is the development branch and `1.2.x` the
  maintenance branch. In a plugin, target the repository's default branch.

## Sign-off

Cacti development uses Developer Certificate of Origin sign-off
(<https://developercertificate.org/>). Sign off your commits:

```sh
git commit -s
```

This adds a `Signed-off-by:` line certifying that you may submit the change
under the project's license.

## Coding style

PHP code follows the php-cs-fixer configuration of Cacti core `develop`
(`.php-cs-fixer.php`), which among other rules uses:

- tabs for indentation;
- single quotes for strings that need no interpolation;
- short array syntax, `[]`.

Before opening a pull request, run what the repository's CI runs. In Cacti
core `develop`, `composer check` runs all of it, including `composer lint`
(PHP syntax), `composer phpstan` (PHPStan), `composer php-cs-fixer`
(formatting, without changes; `composer php-cs-fixit` applies them) and
`composer test`; see its
[CONTRIBUTING.md](https://github.com/Cacti/cacti/blob/develop/CONTRIBUTING.md).
On core `1.2.x` and in a plugin, run `php -l` on the changed files and the
repository's own tests.

Add or update tests for bug fixes and new behaviour.

## Changelog

Follow the repository's changelog convention. Cacti core `develop` does not
take direct edits to `CHANGELOG`: add a one-line fragment under `changelog.d/`
named after the issue or pull request number, such as
`changelog.d/7692.issue` or `changelog.d/7634.feature`, as
[`changelog.d/README.md`](https://github.com/Cacti/cacti/blob/develop/changelog.d/README.md)
describes. Elsewhere, add a line to `CHANGELOG` in the style of the existing
entries.

## Pull requests

- Keep a pull request to one change, based on the current target branch.
- Describe what changed, why, and how you tested it.
