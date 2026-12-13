## Cacti plugin review

This repository is a Cacti plugin. It runs inside Cacti with Cacti's database
and file permissions, so a flaw here is a flaw in the Cacti installation. In
addition to everything above, check the changed lines for the plugin bug
families below. They follow the same rules as every other finding: report only
what the changed lines introduce or expose, keep the output format and the
decision line exactly as specified above, and describe each finding by its
family, location and fix. Never include exploit steps, payloads, proof of
concept requests or a list of other places with the same flaw.

1. **Hook callbacks without permission checks.** `setup.php` registers
   callbacks with `api_plugin_register_hook()`. Core runs a callback inside
   whatever page fires the hook, for whichever user is viewing it, and some
   hooks fire for users with few realms or before login. A callback that acts
   on request input or changes state must check the user's permission itself,
   with `api_user_realm_auth()` or `is_realm_allowed()`, and validate its input.

2. **Realms registered but not enforced.** `api_plugin_register_realm()` maps a
   realm to a list of plugin files, and `include/auth.php` enforces that realm
   only for the files in the list. In files the diff adds or edits, flag a
   page, AJAX endpoint or action that is missing from every realm's file list, a page that serves actions of a more
   privileged realm than the one it is listed under, and an action that should
   need a realm but never calls `api_user_realm_auth()` or `is_realm_allowed()`.

3. **SQL built from stored values in install and upgrade code.**
   `plugin_<name>_install()`, `plugin_<name>_upgrade()` and the table setup they
   call often read settings or existing rows and put them into new statements.
   Stored values are not trusted: they may come from another user, an import or
   an older release. Flag values concatenated into SQL instead of passed to
   `db_execute_prepared()` or the `db_fetch_*_prepared()` functions, or quoted
   with `db_qstr()` where a parameter cannot be used.

4. **Poller code shelling out with device fields.** Poller hooks such as
   `poller_bottom` and the plugin's own poller scripts often run external
   commands for a device. Host name, description, SNMP credentials and other
   device or data source fields are editable by users and must not reach
   `exec()`, `shell_exec()`, `system()`, `passthru()`, `proc_open()`, `popen()`
   or backticks without `cacti_escapeshellarg()` on every argument, or an
   argument array that bypasses the shell.

5. **Pages that skip authentication or CSRF protection.** A web-reachable
   plugin page that the diff adds or edits must include Cacti's `include/auth.php` (for example
   `include('./include/auth.php')` after changing to the Cacti directory) before
   it does any work. Including only `include/global.php`, or `include/cli_check.php`
   in a file that is also reachable over the web, skips the login and realm
   checks. State-changing requests must stay under Cacti's CSRF protection: flag
   code that turns it off, or a plugin handler that changes state on a GET
   request or before the CSRF check runs.
