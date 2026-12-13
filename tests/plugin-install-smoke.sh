#!/usr/bin/env bash
# Checks .github/workflows/plugin-install-smoke.yml: no permissions at the
# workflow level and read-only jobs, actions pinned by SHA without kept
# credentials, timeouts, the install matrix taken from the plan job, and the
# "Validate inputs" step accepting good inputs and rejecting malformed ones.
# Needs bash and mikefarah yq v4.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$root/.github/workflows/plugin-install-smoke.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[[ "$(yq '.on | keys | join(",")' "$workflow")" = workflow_call ]] || fail 'triggers other than workflow_call'
[[ "$(yq '.permissions | length' "$workflow")" = 0 ]] || fail 'workflow permissions are not {}'
for job in plan install; do
	[[ "$(yq ".jobs.$job.permissions | to_entries | map(.key + \"=\" + .value) | join(\",\")" "$workflow")" = contents=read ]] || fail "$job is not read-only"
	[[ "$(yq ".jobs.$job.timeout-minutes" "$workflow")" != null ]] || fail "no timeout on $job"
done
[[ "$(yq '.jobs.install.concurrency.group' "$workflow")" != null ]] || fail 'no concurrency group on install'
# shellcheck disable=SC2016
[[ "$(yq '.jobs.install.strategy.matrix.include' "$workflow")" = '${{ fromJSON(needs.plan.outputs.matrix) }}' ]] || fail 'the install matrix does not come from the plan'
while IFS= read -r uses; do
	[[ "$uses" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$ ]] || fail "action not pinned by SHA: $uses"
done < <(yq '.jobs.*.steps[] | select(has("uses")) | .uses' "$workflow")
[[ "$(yq '[.jobs.*.steps[] | select(.uses == "actions/checkout*") | select(.with.persist-credentials != false)] | length' "$workflow")" = 0 ]] || fail 'a checkout keeps credentials'
[[ "$(yq '.jobs.install.steps[0].name' "$workflow")" = 'Check the planned version' ]] || fail 'the planned version is not checked first'
# shellcheck disable=SC2016
if grep -q '\${{ *\(github\.event\|inputs\|matrix\|steps\|needs\)\.[^}]*}}' <(yq '.jobs.*.steps[].run | select(. != null)' "$workflow"); then
	fail 'a run script expands an expression directly instead of through env'
fi

script=$(yq '.jobs.plan.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[[ -n "$script" ]] || { echo 'FAIL: no Validate inputs step'; exit 1; }

sha=0123456789abcdef0123456789abcdef01234567

check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" WORKFLOW_REF=$sha PLUGIN_DIR=npc FALLBACK_PHP=8.2 EXTRA_PHP_EXTENSIONS= REQUIRED_PLUGINS= \
		"$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

check 0
check 0 EXTRA_PHP_EXTENSIONS='sockets, pcntl' REQUIRED_PLUGINS='thold@v2.0 monitor@develop'
check 1 WORKFLOW_REF=main
for bad in '' '../x' 'a b' 'npc;id'; do
	check 1 PLUGIN_DIR="$bad"
done
check 1 FALLBACK_PHP=8
check 1 EXTRA_PHP_EXTENSIONS='sockets;id'
check 1 REQUIRED_PLUGINS='thold@../x'

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'plugin-install-smoke.yml checks passed'
