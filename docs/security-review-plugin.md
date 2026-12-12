# Plugin section of the security review prompt

`prompts/security-review-plugin.md` adds Cacti plugin bug families to the
security review prompt:

1. hook callbacks registered in `setup.php` that act without a permission
   check;
2. realms registered with `api_plugin_register_realm()` that a page, AJAX
   endpoint or action does not enforce with `api_user_realm_auth()` or
   `is_realm_allowed()`;
3. install and upgrade code that builds SQL from stored values;
4. poller code that passes device fields to a shell;
5. pages that skip `include/auth.php` or Cacti's CSRF protection.

The section names each family, its location and its fix, and keeps the base
prompt's output format and decision line. Like the base prompt, it forbids
exploit steps, payloads and lists of sibling occurrences in the review.

`scripts/compose_prompt.py` builds the prompt a review runs with: the base
prompt unchanged, then the plugin section when `--plugin true` is given or,
with `--plugin auto` (the default), when the repository's `setup.php` defines
a `plugin_<name>_install()` function.

`--base` is the base security review prompt; this repository does not carry
one yet, so the example uses a placeholder path. `--plugin auto` reads
`setup.php` from `--repo`. In a workflow, point `--repo` at the base
revision's checkout, or pass `--plugin true` for a plugin repository, so a
pull request cannot drop the section from its own review by renaming the
install function.

The paths it takes must lie inside the working directory, `RUNNER_TEMP` or
the temporary directory.

```sh
PYTHONPATH=. python3 -P -m scripts.compose_prompt --base path/to/security-review.md \
  --plugin auto --repo ../plugin_example --output /tmp/security-review.md
```

The core functions the section names were checked with `git grep` against
Cacti `develop` and `1.2.x`. `tests/security-review-plugin.sh` runs the tests;
with `CACTI_CORE_DIR` set to a Cacti clone it repeats that check at
`CACTI_CORE_REF` (default `HEAD`).
