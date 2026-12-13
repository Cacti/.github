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

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'plugin-ci.yml checks passed'
