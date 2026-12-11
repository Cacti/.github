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

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'plugin-ci.yml checks passed'
