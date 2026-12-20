#!/usr/bin/env bash
# Checks .github/workflows/plugin-ci.yml: tools_ref is required and has no
# default, the shared tooling is checked out at tools_ref, and the
# "Validate inputs" step accepts good inputs and rejects malformed ones.
# Needs bash and mikefarah yq v4.
set -euo pipefail

workflow="$(dirname "$0")/../.github/workflows/plugin-ci.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[ "$(yq '.on.workflow_call.inputs.tools_ref.required' "$workflow")" = true ] || fail 'tools_ref is not required'
[ "$(yq '.on.workflow_call.inputs.tools_ref | has("default")' "$workflow")" = false ] || fail 'tools_ref has a default'

[ "$(yq '[.jobs.plugin-tests.steps[] | select(.with.path == "ci-tools")] | length' "$workflow")" = 1 ] || fail 'expected one ci-tools checkout'
# shellcheck disable=SC2016
[ "$(yq '.jobs.plugin-tests.steps[] | select(.with.path == "ci-tools") | .with.repository' "$workflow")" = Cacti/cacti ] || fail 'ci-tools is not checked out from Cacti/cacti'
# shellcheck disable=SC2016
[ "$(yq '.jobs.plugin-tests.steps[] | select(.with.path == "ci-tools") | .with.ref' "$workflow")" = '${{ inputs.tools_ref }}' ] || fail 'ci-tools is not checked out at tools_ref'

# BASE_REF is the base that the checked out merge commit was made from, and
# only one step reads the base SHA that the event recorded.
# shellcheck disable=SC2016
readers=$(yq '[.jobs.plugin-tests.steps[] | select((.env // {}) | to_entries | map(.value) | contains(["${{ github.event.pull_request.base.sha }}"])) | .name] | join(",")' "$workflow")
[ "$readers" = 'Resolve the pull request base' ] || fail "steps reading the recorded base SHA: $readers"

base_script=$(yq '.jobs.plugin-tests.steps[] | select(.name == "Resolve the pull request base") | .run' "$workflow")
[ -n "$base_script" ] || { echo 'FAIL: no Resolve the pull request base step'; exit 1; }
repository=$(mktemp -d)
trap 'rm -rf "$repository"' EXIT

in_repository() {
	git -C "$repository" -c user.name=Fixture -c user.email=fixture@example.invalid -c commit.gpgsign=false "$@"
}

in_repository init --quiet --initial-branch=develop
in_repository commit --quiet --allow-empty -m recorded
recorded=$(in_repository rev-parse HEAD)
in_repository checkout --quiet -b feature
in_repository commit --quiet --allow-empty -m change
in_repository checkout --quiet develop
in_repository commit --quiet --allow-empty -m 'another pull request'
moved=$(in_repository rev-parse HEAD)
in_repository merge --quiet --no-ff -m merge feature

# Prints the BASE_REF line for an event name and a recorded base SHA.
resolve_base() {
	: > "$repository/env"
	(cd "$repository" && env -i PATH="$PATH" EVENT_NAME="$1" PR_BASE_SHA="$2" GITHUB_ENV="$repository/env" bash -c "$base_script")
	cat "$repository/env"
}

[ "$(resolve_base pull_request "$recorded")" = "BASE_REF=$moved" ] || fail 'the base is not the first parent of the merge commit'
[ "$(resolve_base pull_request_target "$recorded")" = "BASE_REF=$recorded" ] || fail 'pull_request_target does not use the recorded base'
[ "$(resolve_base push '')" = 'BASE_REF=' ] || fail 'BASE_REF is set without a pull request'
in_repository checkout --quiet feature
[ "$(resolve_base pull_request "$recorded")" = "BASE_REF=$recorded" ] || fail 'a checkout of the head does not use the recorded base'

script=$(yq '.jobs.plugin-tests.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[ -n "$script" ] || { echo 'FAIL: no Validate inputs step'; exit 1; }

sha=0123456789012345678901234567890123456789

# Runs the step with the defaults below overridden by NAME=value arguments.
# Prints the step's exit status and output.
validate() {
	local out status=0
	out=$(env -i PATH="$PATH" GITHUB_OUTPUT=/dev/null \
		PLUGIN_DIR=cycle CACTI_REF=1.2.x PHP_VERSION=8.4 E2E_PREFIX= COVERAGE_THRESHOLD=100 \
		TOOLS_REF=$sha EXTRA_PHP_EXTENSIONS= EXTRA_APT_PACKAGES= REQUIRED_PLUGINS= \
		CORE_DEV_TOOLS='lint php-cs-fixer phpstan' POLLER_WAIT_SECONDS=0 LOG_EXCLUDE_PATTERN= EXTRA_COVERAGE= \
		COVERAGE_DRIVER=xdebug EVENT_NAME=push GITHUB_WORKSPACE=/w \
		"$@" bash -e -c "$script" 2>&1) || status=$?
	printf '%s\n%s' "$status" "$out"
}

accept() {
	local result
	result=$(validate "$@")
	[ "${result%%$'\n'*}" = 0 ] || fail "rejected: $* (${result#*$'\n'})"
}

reject() {
	local expected=$1 result
	shift
	result=$(validate "$@")
	if [ "${result%%$'\n'*}" = 0 ]; then
		fail "accepted: $*"
	elif [[ "$result" != *"$expected"* ]]; then
		fail "wrong message for $*: ${result#*$'\n'}"
	fi
}

accept
accept CACTI_REF=develop E2E_PREFIX=MAINT COVERAGE_THRESHOLD=80 PHP_VERSION=8.6
accept CACTI_REF=$sha EXTRA_PHP_EXTENSIONS='sockets, ssh2' EXTRA_APT_PACKAGES='libssh2-1 jq'
accept REQUIRED_PLUGINS="thold@develop syslog@release/4.2 monitor@$sha"
accept CORE_DEV_TOOLS='lint php-cs-fixer'
accept CORE_DEV_TOOLS=
accept POLLER_WAIT_SECONDS=1800
accept LOG_EXCLUDE_PATTERN='BACKUP WARNING: Cacti Backup Plugin is Disabled by User'
accept LOG_EXCLUDE_PATTERN=$'first line\nsecond|third'
accept EXTRA_COVERAGE=$'coverage/e2e.xml\ncoverage/e2e/*.xml\n'

for ref in develop release/1.2.31 0123456 ABCDEF0123ABCDEF0123ABCDEF0123ABCDEF0123 "$sha"$'\n'x ''; do
	reject 'tools_ref must be a full commit SHA' TOOLS_REF="$ref"
done

reject 'plugin_dir must be a plain directory name' PLUGIN_DIR=../cycle
reject 'cacti_ref must be a branch, tag or commit' CACTI_REF=-x
reject 'cacti_ref must be a branch, tag or commit' CACTI_REF=a..b
reject 'php_versions entries must look like 8.4' PHP_VERSION='8.4; id'
reject 'e2e_prefix must be an upper case identifier' E2E_PREFIX=maint
reject 'coverage_threshold must be between 0 and 100' COVERAGE_THRESHOLD=101
reject 'extra_php_extensions must be' EXTRA_PHP_EXTENSIONS=',snmp'
reject 'extra_apt_packages must be' EXTRA_APT_PACKAGES='jq;id'
reject 'required_plugins entries must look like name@ref' REQUIRED_PLUGINS=thold
reject 'required_plugins entries must look like name@ref' REQUIRED_PLUGINS='thold@../x'
reject 'required_plugins refs must be a branch, tag or full commit SHA' REQUIRED_PLUGINS=thold@0123abc
reject 'required_plugins must not list plugin_dir itself' REQUIRED_PLUGINS=cycle@develop
reject 'extra_php_extensions must be' EXTRA_PHP_EXTENSIONS=$'sockets,\nssh2'
reject 'core_dev_tools entries must be' CORE_DEV_TOOLS='lint; id'
reject 'core_dev_tools entries must be' CORE_DEV_TOOLS='lint psalm'
reject 'poller_wait_seconds must be' POLLER_WAIT_SECONDS=1801
reject 'poller_wait_seconds must be' POLLER_WAIT_SECONDS=1.5
reject 'poller_wait_seconds must be' POLLER_WAIT_SECONDS=18446744073709551615
reject 'poller_wait_seconds must be' POLLER_WAIT_SECONDS=-1
reject 'log_exclude_pattern must be' LOG_EXCLUDE_PATTERN='WARNING|'
reject 'log_exclude_pattern must be' LOG_EXCLUDE_PATTERN=$'WARNING\n'
reject 'log_exclude_pattern must be' LOG_EXCLUDE_PATTERN='.*'
reject 'log_exclude_pattern must be' LOG_EXCLUDE_PATTERN='(unclosed'
reject 'extra_coverage entries must be' EXTRA_COVERAGE='/tmp/clover.xml'
reject 'extra_coverage entries must be' EXTRA_COVERAGE='../clover.xml'
reject 'extra_coverage entries must be' EXTRA_COVERAGE='a.xml; id'

# The default log_error_pattern against lines as Cacti's error handler and
# cacti_log() write them.
log_pattern=$(yq '.on.workflow_call.inputs.log_error_pattern.default' "$workflow")
while IFS= read -r line; do
	grep -qE -- "$log_pattern" <<< "$line" || fail "log_error_pattern misses: $line"
done <<'LINES'
2026-12-16 10:00:00 - ERROR PHP ERROR in  Plugin 'demo': Uncaught Error: x in file: /a.php  on line: 3
2026-12-16 10:00:00 - ERROR PHP PARSE in  Plugin 'demo': syntax error in file: /a.php  on line: 3
2026-12-16 10:00:00 - ERROR PHP WARNING in  Plugin 'demo': Undefined variable $x in file: /a.php  on line: 3
2026-12-16 10:00:00 - ERROR PHP USER_WARNING in  Plugin 'demo': x in file: /a.php  on line: 3
2026-12-16 10:00:00 - ERROR PHP WARNING: Undefined variable $x in file: /a.php  on line: 3
2026-12-16 10:00:00 - CMDPHP ERRORS DETECTED - DISABLING PLUGIN 'demo'
2026-12-16 10:00:00 - DBCALL ERROR: SQL Exec Failed
LINES
while IFS= read -r line; do
	! grep -qE -- "$log_pattern" <<< "$line" || fail "log_error_pattern matches: $line"
done <<'LINES'
2026-12-16 10:00:00 - ERROR PHP DEPRECATED in  Plugin 'demo': x is deprecated in file: /a.php  on line: 3
2026-12-16 10:00:00 - ERROR PHP NOTICE in  Plugin 'demo': x in file: /a.php  on line: 3
2026-12-16 10:00:00 - SYSTEM STATS: Time:1.5 Method:cmd.php Processes:1
2026-12-16 10:00:00 - PLUGIN Plugin 'demo' reported no warnings
LINES

# The "Read the unmeasured file list" step merges the coverage_unmeasured input
# with .github/coverage-unmeasured.txt into $RUNNER_TEMP/coverage-unmeasured.list.
unmeasured_script=$(yq '.jobs.plugin-tests.steps[] | select(.name == "Read the unmeasured file list") | .run' "$workflow")
[ -n "$unmeasured_script" ] || { echo 'FAIL: no Read the unmeasured file list step'; exit 1; }

# Usage: unmeasured_run <input> <file content or -> for no file>; prints the
# status on the first line, then the merged list (or the error output).
unmeasured_run() {
	local dir status=0 out
	dir=$(mktemp -d)
	mkdir -p "$dir/plugin/.github" "$dir/plugin/lib" "$dir/tmp"
	touch "$dir/plugin/a.php" "$dir/plugin/lib/x.php" "$dir/plugin/lib/y.php"
	ln -s a.php "$dir/plugin/lib/link.php"
	[ "$2" = - ] || printf '%s' "$2" > "$dir/plugin/.github/coverage-unmeasured.txt"
	out=$(cd "$dir/plugin" && env -i PATH="$PATH" RUNNER_TEMP="$dir/tmp" COVERAGE_UNMEASURED="$1" \
		bash -e -c "$unmeasured_script" 2>&1) || status=$?
	[ "$status" -ne 0 ] || out=$(cat "$dir/tmp/coverage-unmeasured.list")
	rm -rf "$dir"
	printf '%s\n%s' "$status" "$out"
}

expect_list() {
	local expected=$1 result got
	shift
	result=$(unmeasured_run "$@")
	[ "${result%%$'\n'*}" = 0 ] || { fail "unmeasured rejected: $* (${result#*$'\n'})"; return; }
	# The command substitution drops a trailing newline, so an empty list leaves just the status.
	got=${result#0}
	got=${got#$'\n'}
	[ "$got" = "$expected" ] || fail "unmeasured list for $*: got $got"
}

expect_reject() {
	local result
	result=$(unmeasured_run "$@")
	[ "${result%%$'\n'*}" != 0 ] || fail "unmeasured accepted: $*"
	[[ "$result" == *'coverage-unmeasured.txt'* ]] || fail "unmeasured wrong message for $*: ${result#*$'\n'}"
}

expect_list '' '' -
expect_list $'b.php\nc.php' $'b.php\n\nc.php\n' -
expect_list $'a.php\nb.php' '' $'# comment\n  a.php  \r\nb.php # trailing\n\n'
expect_list $'a.php\nb.php' $'b.php\n' $'a.php\nb.php'
expect_list $'a.php\nlib/x.php\nlib/y.php' '' $'a.php\nlib/*.php'
expect_list a.php '' $'a.php\nmissing/*.php'
expect_list $'a.php\nlib/x.php\nlib/y.php' '' $'*.php\nlib/**'
expect_list $'.github/coverage-unmeasured.txt' '' '.github/*.txt'
expect_list 'last.php' '' 'last.php'
expect_reject '' '/etc/passwd'
expect_reject '' '../other/x.php'
expect_reject '' 'lib/../../x.php'
expect_reject '' 'a.php; id'
# shellcheck disable=SC2016
expect_reject '' '$(id).php'
expect_reject '' '-rf'
expect_reject '' 'a b.php'
expect_reject '' './a.php'
expect_reject '' 'lib//x.php'
expect_reject '' 'lib/./x.php'
expect_reject '' 'lib/'
expect_reject '' '.'

# The fast checks run in their own job on the same PHP matrix, before the
# integration job, and the integration job no longer repeats them.
# shellcheck disable=SC2016
[ "$(yq '.jobs.fast-checks.strategy.matrix.php' "$workflow")" = '${{ fromJSON(inputs.php_versions) }}' ] || fail 'fast-checks does not use the php_versions matrix'
[ "$(yq '.jobs.fast-checks | has("services") or has("container")' "$workflow")" = false ] || fail 'fast-checks has a service or container'
[ "$(yq '.jobs.fast-checks.timeout-minutes' "$workflow")" != null ] || fail 'fast-checks has no timeout'
[ "$(yq '.jobs.plugin-tests.needs' "$workflow")" = fast-checks ] || fail 'plugin-tests does not need fast-checks'
# A job skipped after a failed need counts as passed for a required check,
# so the integration job must run and fail instead of being skipped.
# shellcheck disable=SC2016
[ "$(yq '.jobs.plugin-tests.if' "$workflow")" = '${{ !cancelled() }}' ] || fail 'plugin-tests is skipped, not failed, when fast-checks fails'
[ "$(yq '.jobs.plugin-tests.steps[0].if' "$workflow")" = "needs.fast-checks.result != 'success'" ] || fail 'plugin-tests does not stop first when fast-checks failed'
for step in "Check the plugin's PHP syntax" "Check the plugin's own core stubs"; do
	[ "$(yq "[.jobs.fast-checks.steps[] | select(.name == \"$step\")] | length" "$workflow")" = 1 ] || fail "fast-checks lacks: $step"
	[ "$(yq "[.jobs.plugin-tests.steps[] | select(.name == \"$step\")] | length" "$workflow")" = 0 ] || fail "plugin-tests still runs: $step"
done
# shellcheck disable=SC2016
[ "$(yq '.jobs.fast-checks.steps[] | select(.with.path == "ci-tools") | .with.ref' "$workflow")" = '${{ inputs.tools_ref }}' ] || fail 'fast-checks ci-tools is not checked out at tools_ref'
[ "$(yq '[.jobs.*.steps[] | select(has("uses")) | select(.uses == "actions/checkout*") | select(.with.persist-credentials != false)] | length' "$workflow")" = 0 ] || fail 'a checkout keeps credentials'
grep -q 'sudo -u www-data env PHP_CLI_SERVER_WORKERS=4 nohup php -S ' <(yq '.jobs.plugin-tests.steps[] | select(.name == "Serve Cacti for the end-to-end tests") | .run' "$workflow") || fail 'the end-to-end server does not set PHP_CLI_SERVER_WORKERS'

# The guard must really stop the job, and the setup step must use the
# driver and ini values that "Validate inputs" chose.
stop=$(yq '.jobs.plugin-tests.steps[0]' "$workflow")
grep -q 'exit 1' <<< "$(yq '.run' <<< "$stop")" || fail 'the stop step does not exit 1'
[ "$(yq 'has("continue-on-error")' <<< "$stop")" = false ] || fail 'the stop step may continue on error'
setup=$(yq '.jobs.plugin-tests.steps[] | select(.uses == "Cacti/.github/actions/setup-php-composer@*")' "$workflow")
# shellcheck disable=SC2016
[ "$(yq '.with.coverage' <<< "$setup")" = '${{ steps.inputs.outputs.coverage-driver }}' ] || fail 'setup-php-composer ignores the chosen coverage driver'
# shellcheck disable=SC2016
[ "$(yq '.with.ini-values' <<< "$setup")" = '${{ steps.inputs.outputs.ini-values }}' ] || fail 'setup-php-composer ignores the chosen ini values'
[ "$(yq '.jobs.fast-checks.steps[0].name' "$workflow")" = 'Validate inputs' ] || fail 'fast-checks does not validate its inputs first'
# shellcheck disable=SC2016
[ "$(yq ".jobs.fast-checks.steps[] | select(.name == \"Check the plugin's PHP syntax\") | .run" "$workflow")" = $'set -euo pipefail\nfind . -path ./vendor -prune -o -type f -name \'*.php\' -print0 | xargs -0 -r -n1 php -l' ] || fail 'the PHP syntax check changed'
# shellcheck disable=SC2016
grep -q 'cacti-stubs.php" check "$CACTI_DIR" "${files\[@\]}"' <<< "$(yq ".jobs.fast-checks.steps[] | select(.name == \"Check the plugin's own core stubs\") | .run" "$workflow")" || fail 'the core stub check changed'

fast_script=$(yq '.jobs.fast-checks.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
fast() {
	env -i PATH="$PATH" GITHUB_OUTPUT=/dev/null PLUGIN_DIR=cycle CACTI_REF=1.2.x PHP_VERSION=8.4 TOOLS_REF=$sha \
		EXTRA_PHP_EXTENSIONS= "$@" bash -e -c "$fast_script" > /dev/null 2>&1
}
fast || fail 'fast-checks rejected the defaults'
fast EXTRA_PHP_EXTENSIONS='sockets, pcntl' || fail 'fast-checks rejected extra extensions'
for bad in PLUGIN_DIR=../x CACTI_REF=a..b PHP_VERSION=latest TOOLS_REF=main 'EXTRA_PHP_EXTENSIONS=a;b'; do
	! fast "$bad" || fail "fast-checks accepted $bad"
done

# coverage_driver: auto keeps Xdebug where the gate reads the report, and pcov
# gets a pcov.directory that covers the plugin.
[ "$(yq '.on.workflow_call.inputs.coverage_driver.default' "$workflow")" = xdebug ] || fail 'coverage_driver does not default to xdebug'
# Usage: driver_output NAME=value...; prints the step's coverage-driver and ini-values outputs.
driver_output() {
	local out
	out=$(mktemp)
	validate GITHUB_OUTPUT="$out" "$@" > /dev/null
	grep -E '^(coverage-driver|ini-values)=' "$out" | tr '\n' '|'
	rm -f "$out"
}
base_ini='post_max_size=256M, max_execution_time=60, date.timezone=America/New_York'
[ "$(driver_output)" = "coverage-driver=xdebug|ini-values=$base_ini|" ] || fail "default driver: $(driver_output)"
[ "$(driver_output COVERAGE_DRIVER=pcov)" = "coverage-driver=pcov|ini-values=$base_ini, pcov.directory=/w/cacti/plugins/cycle|" ] || fail "pcov driver: $(driver_output COVERAGE_DRIVER=pcov)"
[ "$(driver_output COVERAGE_DRIVER=auto EVENT_NAME=pull_request)" = "coverage-driver=xdebug|ini-values=$base_ini|" ] || fail 'auto on a gated pull request is not xdebug'
[[ "$(driver_output COVERAGE_DRIVER=auto EVENT_NAME=pull_request COVERAGE_THRESHOLD=0)" == coverage-driver=pcov* ]] || fail 'auto with threshold 0 is not pcov'
[[ "$(driver_output COVERAGE_DRIVER=auto EVENT_NAME=push)" == coverage-driver=pcov* ]] || fail 'auto on a push is not pcov'
accept COVERAGE_DRIVER=pcov
accept COVERAGE_DRIVER=auto
reject 'coverage_driver must be' COVERAGE_DRIVER=none
reject 'coverage_driver must be' COVERAGE_DRIVER='xdebug,pcov'
reject 'coverage_driver must be' COVERAGE_DRIVER=

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'plugin-ci.yml checks passed'
