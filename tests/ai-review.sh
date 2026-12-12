#!/usr/bin/env bash
# Checks the reusable AI review workflows (ai-security-review.yml,
# ai-dependency-review.yml, ai-issue-triage.yml): workflow_call only, no
# pull_request_target, pinned actions, least-privilege jobs with timeouts and
# concurrency, credentials not persisted, the API key only in the review
# step, no expressions in run scripts, and input validation. Then runs the
# Python tests for the scripts. Needs bash, python3 and mikefarah yq v4.
set -euo pipefail

root="$(dirname "$0")/.."
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

# check <expected status> <script> NAME=value...: runs the script with the
# given environment and compares the exit status (0 or nonzero).
check() {
	local expected=$1 script=$2 status=0
	shift 2
	env -i PATH="$PATH" "$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

declare -A review_step=(
	[ai-security-review]='Run the security review'
	[ai-dependency-review]='Review the update'
	[ai-issue-triage]='Classify and label the issue'
)
sha=0123456789abcdef0123456789abcdef01234567

for name in "${!review_step[@]}"; do
	workflow="$root/.github/workflows/$name.yml"
	[[ "$(yq '.on | keys | join(",")' "$workflow")" = workflow_call ]] || fail "$name: triggers other than workflow_call"
	grep -q pull_request_target "$workflow" && fail "$name: mentions pull_request_target"
	[[ "$(yq '.permissions | to_entries | map(.key + "=" + .value) | join(",")' "$workflow")" = contents=read ]] || fail "$name: workflow permissions"
	[[ "$(yq '.on.workflow_call.secrets.ANTHROPIC_API_KEY.required' "$workflow")" = false ]] || fail "$name: secret is required"
	[[ "$(yq '.on.workflow_call.inputs.workflow_ref.required' "$workflow")" = true ]] || fail "$name: workflow_ref is optional"
	[[ "$(yq '.jobs | length' "$workflow")" = 1 ]] || fail "$name: more than one job"
	for key in timeout-minutes concurrency permissions; do
		[[ "$(yq ".jobs[] | has(\"$key\")" "$workflow")" = true ]] || fail "$name: job has no $key"
	done
	[[ "$(yq '[.jobs[].permissions | to_entries[] | select(.value == "write")] | length' "$workflow")" = 1 ]] || fail "$name: more than one write permission"
	while read -r line; do
		[[ "$line" =~ @[0-9a-f]{40}\ \#\ v[0-9] ]] || fail "$name: action not pinned by SHA with a version comment: $line"
	done < <(grep -E '^\s*(- )?uses:' "$workflow")
	[[ "$(yq '[.jobs[].steps[] | select(.uses == "actions/checkout@*") | .with.persist-credentials] | all_c(. == false)' "$workflow")" = true ]] || fail "$name: a checkout keeps credentials"
	[[ "$(yq '[.jobs[].steps[] | select(.env.ANTHROPIC_API_KEY) | .name] | join(",")' "$workflow")" = "${review_step[$name]}" ]] || fail "$name: API key outside the review step"
	if yq '.jobs[].steps[].run // ""' "$workflow" | grep -q '\${{'; then
		fail "$name: expression in a run script"
	fi
	# Validate inputs, with the pull request SHAs the security review also needs.
	validate=$(yq '.jobs[].steps[] | select(.name == "Validate inputs") | .run' "$workflow")
	[[ -n "$validate" ]] || fail "$name: no Validate inputs step"
	good=(WORKFLOW_REF=$sha MODEL= HOTSPOTS= BASE_SHA=$sha HEAD_SHA=$sha)
	check 0 "$validate" "${good[@]}"
	check 0 "$validate" "${good[@]}" MODEL=claude-opus-5-5
	for bad in WORKFLOW_REF=main WORKFLOW_REF="$sha;id" 'MODEL=x y' 'MODEL=$(id)'; do
		check 1 "$validate" "${good[@]}" "$bad"
	done
done

validate=$(yq '.jobs[].steps[] | select(.name == "Validate inputs") | .run' "$root/.github/workflows/ai-security-review.yml")
check 0 "$validate" WORKFLOW_REF=$sha MODEL= BASE_SHA=$sha HEAD_SHA=$sha 'HOTSPOTS=setup.php lib/functions.php'
for bad in 'HOTSPOTS=../x.php' 'HOTSPOTS=/etc/passwd' 'HOTSPOTS=a/../../b' 'HOTSPOTS=-x' BASE_SHA=main; do
	check 1 "$validate" WORKFLOW_REF=$sha MODEL= HOTSPOTS= BASE_SHA=$sha HEAD_SHA=$sha "$bad"
done

python3 "$root/tests/python/test_ai_review.py" 2>&1 | tail -1 | grep -q '^OK' || fail 'Python tests failed'

if [[ "$failures" -gt 0 ]]; then
	exit 1
fi
echo 'AI review workflow checks passed'
