# ChangeLog

--- 2.0 ---

* issue#84: Treat maintenance windows as start-inclusive and end-exclusive so a poller run at the exact scheduled start is covered
* dev: Require PHP 8.0 or later; CI tests PHP 8.2 through 8.6, and the code uses PHP 8 idioms such as `str_starts_with()` and `??`

--- 1.3 ---

* issue: Fix some PHP 8.1.2 compatibility issues

