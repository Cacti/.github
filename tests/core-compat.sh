#!/usr/bin/env bash
# Checks .github/workflows/core-compat.yml: least-privilege permissions, no
# pull_request_target, actions pinned by SHA without kept credentials, the
# API key only in the judge step, and the "Validate inputs" step accepting
# good inputs and rejecting malformed ones. Then runs the Python tests for
# scripts/core_functions.py and scripts/core_compat.py.
# Needs bash, python3 and mikefarah yq v4.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$root/.github/workflows/core-compat.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[[ "$(yq '.on | keys | join(",")' "$workflow")" = workflow_call ]] || fail 'triggers other than workflow_call'
[[ "$(yq '.permissions | to_entries | map(.key + "=" + .value) | join(",")' "$workflow")" = contents=read ]] || fail 'workflow permissions are not contents: read'
[[ "$(yq '.jobs.core-compat.permissions | to_entries | map(.key + "=" + .value) | sort | join(",")' "$workflow")" = contents=read,pull-requests=write ]] || fail 'job permissions are not contents: read and pull-requests: write'
[[ "$(yq '.jobs.core-compat.timeout-minutes' "$workflow")" != null ]] || fail 'no job timeout'
[[ "$(yq '.jobs.core-compat.concurrency.group' "$workflow")" != null ]] || fail 'no job concurrency group'
while IFS= read -r uses; do
	[[ "$uses" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$ ]] || fail "action not pinned by SHA: $uses"
done < <(yq '.jobs.*.steps[] | select(has("uses")) | .uses' "$workflow")
[[ "$(yq '[.jobs.*.steps[] | select(has("uses")) | select(.with.persist-credentials != false)] | length' "$workflow")" = 0 ]] || fail 'a checkout keeps credentials'
[[ "$(yq '[.jobs.*.steps[] | select(.env.ANTHROPIC_API_KEY != null) | .name] | join(",")' "$workflow")" = 'Judge the borderline hits' ]] || fail 'the API key reaches a step other than the judge'
[[ "$(yq '[.jobs.*.steps[] | select(.env.GITHUB_TOKEN != null) | .name] | join(",")' "$workflow")" = Report ]] || fail 'the token reaches a step other than Report'
[[ "$(yq '.on.workflow_call.inputs.blocking.default' "$workflow")" = false ]] || fail 'blocking is on by default'
diff_run=$(yq '.jobs.core-compat.steps[] | select(.name == "Check the changed lines") | .run' "$workflow")
grep -q -- '-c core.quotePath=false diff ' <<< "$diff_run" || fail 'git diff quotes non-ASCII paths'
for flag in --text --no-ext-diff --no-textconv --src-prefix=a/ --dst-prefix=b/; do
	grep -q -- " $flag " <<< "$diff_run" || fail "git diff lacks $flag"
done
# shellcheck disable=SC2016
report_if='${{ !cancelled() && hashFiles('"'"'core-compat/report.json'"'"') != '"'"''"'"' }}'
[[ "$(yq '.jobs.core-compat.steps[] | select(.name == "Report") | .if' "$workflow")" = "$report_if" ]] || fail 'Report does not run after a failed step'
[[ "$(yq '.on.workflow_call.secrets.ANTHROPIC_API_KEY.required' "$workflow")" = false ]] || fail 'the API key is required'
# shellcheck disable=SC2016
if grep -q '\${{ *\(github\.event\|inputs\)\.[^}]*}}' <(yq '.jobs.*.steps[].run | select(. != null)' "$workflow"); then
	fail 'a run script expands an expression directly instead of through env'
fi

script=$(yq '.jobs.core-compat.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[[ -n "$script" ]] || { echo 'FAIL: no Validate inputs step'; exit 1; }

sha=0123456789abcdef0123456789abcdef01234567

# check <expected status> NAME=value...: runs the step with the defaults
# below overridden and compares the exit status (0 or nonzero).
check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" WORKFLOW_REF=$sha PLUGIN_INFO=INFO MODEL=claude-opus-5-5 BASE_SHA=$sha HEAD_SHA=$sha \
		"$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

check 0
check 0 PLUGIN_INFO=plugin/INFO
check 0 MODEL=claude-sonnet-5-5
for bad in '' main 0123456 "${sha^^}" "$sha "; do
	check 1 WORKFLOW_REF="$bad"
done
for bad in '' ../INFO /etc/passwd 'a/../../b' 'INFO;id' $'INFO\nx'; do
	check 1 PLUGIN_INFO="$bad"
done
for bad in '' 'Claude' 'a b' 'm;id'; do
	check 1 MODEL="$bad"
done
check 1 BASE_SHA=
check 1 HEAD_SHA=abc

python3 "$root/tests/python/test_core_compat.py" || fail 'Python tests for the core-compat scripts'

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'core-compat.yml checks passed'
