#!/usr/bin/env bash
# Checks .github/workflows/plugin-release-checks.yml: no permissions at the
# workflow level, a read-only job that checks out the plugin and a write job
# that does not, actions pinned by SHA without kept credentials, the token
# only where it is used, advisory by default, and the "Validate inputs" step
# accepting good inputs and rejecting malformed ones. Then runs the Python
# tests for scripts/plugin_release.py.
# Needs bash, python3, git and mikefarah yq v4.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$root/.github/workflows/plugin-release-checks.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[[ "$(yq '.on | keys | join(",")' "$workflow")" = workflow_call ]] || fail 'triggers other than workflow_call'
[[ "$(yq '.permissions | length' "$workflow")" = 0 ]] || fail 'workflow permissions are not {}'
[[ "$(yq '.jobs.checks.permissions | to_entries | map(.key + "=" + .value) | sort | join(",")' "$workflow")" = contents=read,pull-requests=read ]] || fail 'the checks job is not read-only'
[[ "$(yq '.jobs.report.permissions | to_entries | map(.key + "=" + .value) | sort | join(",")' "$workflow")" = contents=read,issues=write,pull-requests=write ]] || fail 'report job permissions are not contents read and issues and pull-requests write'
[[ "$(yq '[.jobs.report.steps[] | select(.with.path == "plugin")] | length' "$workflow")" = 0 ]] || fail 'the write job checks out the plugin'
[[ "$(yq '.jobs.report.steps[] | select(has("uses")) | .with.sparse-checkout' "$workflow")" = scripts ]] || fail 'the write job checks out more than the scripts'
for job in checks report; do
	[[ "$(yq ".jobs.$job.timeout-minutes" "$workflow")" != null ]] || fail "no timeout on $job"
	[[ "$(yq ".jobs.$job.concurrency.group" "$workflow")" != null ]] || fail "no concurrency group on $job"
done
while IFS= read -r uses; do
	[[ "$uses" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$ ]] || fail "action not pinned by SHA: $uses"
done < <(yq '.jobs.*.steps[] | select(has("uses")) | .uses' "$workflow")
[[ "$(yq '[.jobs.*.steps[] | select(has("uses")) | select(.with.persist-credentials != false)] | length' "$workflow")" = 0 ]] || fail 'a checkout keeps credentials'
[[ "$(yq '[.jobs.*.steps[] | select(.env.GITHUB_TOKEN != null) | .name] | join(",")' "$workflow")" = 'Lint INFO, PHP floors, CHANGELOG and README,Check the version bump,Report' ]] || fail 'the token reaches a step that does not use it'
[[ "$(yq '.on.workflow_call.inputs.mode.default' "$workflow")" = advisory ]] || fail 'the default mode is not advisory'
[[ "$(yq '.on.workflow_call.inputs.workflow_ref | has("default")' "$workflow")" = false ]] || fail 'workflow_ref has a default'
# shellcheck disable=SC2016
if grep -q '\${{ *\(github\.event\|inputs\|steps\|needs\)\.[^}]*}}' <(yq '.jobs.*.steps[].run | select(. != null)' "$workflow"); then
	fail 'a run script expands an expression directly instead of through env'
fi

script=$(yq '.jobs.checks.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[[ -n "$script" ]] || { echo 'FAIL: no Validate inputs step'; exit 1; }

sha=0123456789abcdef0123456789abcdef01234567

# check <expected status> NAME=value...: runs the step with the defaults
# below overridden and compares the exit status (0 or nonzero).
check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" GITHUB_OUTPUT=/dev/null WORKFLOW_REF=$sha PLUGIN_INFO=INFO MODE=advisory \
		EVENT_NAME=pull_request BASE_SHA=$sha HEAD_SHA=$sha RELEASE_TAG= REF_NAME= \
		"$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

check 0
check 0 MODE=blocking PLUGIN_INFO=plugin/INFO
check 0 EVENT_NAME=release RELEASE_TAG=v5.0.1 BASE_SHA= HEAD_SHA=
check 0 EVENT_NAME=push REF_NAME=5.1 BASE_SHA= HEAD_SHA=
for bad in '' main 0123456 "$sha "; do
	check 1 WORKFLOW_REF="$bad"
done
for bad in '' ../INFO /etc/passwd 'a/../../b' 'INFO;id' $'INFO\nx'; do
	check 1 PLUGIN_INFO="$bad"
done
check 1 MODE=strict
check 1 BASE_SHA=
check 1 EVENT_NAME=release RELEASE_TAG='v1;id' BASE_SHA= HEAD_SHA=
check 1 EVENT_NAME=push REF_NAME='-v1' BASE_SHA= HEAD_SHA=

python3 "$root/tests/python/test_plugin_release.py" || fail 'Python tests for scripts/plugin_release.py'

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'plugin-release-checks.yml checks passed'
