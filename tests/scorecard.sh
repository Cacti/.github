#!/usr/bin/env bash
# Checks .github/workflows/scorecard.yml against the rules the Scorecard API
# applies before it accepts published results: no workflow-level env,
# defaults or write permissions; id-token: write only on the analysis job; and
# an analysis job on an Ubuntu runner with no env, defaults, containers,
# services or run steps, using only the approved actions pinned by SHA.
# Needs bash and mikefarah yq v4.
set -euo pipefail

workflow="$(dirname "$0")/../.github/workflows/scorecard.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

for key in env defaults; do
	[[ "$(yq "has(\"$key\")" "$workflow")" = false ]] || fail "workflow-level $key"
	[[ "$(yq ".jobs.analysis | has(\"$key\")" "$workflow")" = false ]] || fail "job-level $key"
done
[[ "$(yq '.permissions | to_entries | map(select(.value == "write")) | length' "$workflow")" = 0 ]] || fail 'workflow-level write permission'
[[ "$(yq '[.jobs | to_entries[] | select(.key != "analysis") | .value.permissions["id-token"] | select(. == "write")] | length' "$workflow")" = 0 ]] || fail 'id-token: write outside the analysis job'
[[ "$(yq '.jobs.analysis.permissions | to_entries | map(select(.value == "write") | .key) | sort | join(",")' "$workflow")" = id-token,security-events ]] || fail 'analysis job writes other than id-token and security-events'
[[ "$(yq '.jobs.analysis | has("container") or has("services")' "$workflow")" = false ]] || fail 'analysis job has a container or services'
[[ "$(yq '.jobs.analysis.runs-on' "$workflow")" =~ ^ubuntu- ]] || fail 'analysis job is not on an Ubuntu runner'
[[ "$(yq '[.jobs.analysis.steps[] | select(has("run"))] | length' "$workflow")" = 0 ]] || fail 'analysis job has a run step'
[[ "$(yq '.jobs.analysis.steps[] | select(.uses == "ossf/scorecard-action@*") | .with.publish_results' "$workflow")" = true ]] || fail 'results are not published'
[[ "$(yq '.jobs.analysis.steps[] | select(.name == "Checkout") | .with.persist-credentials' "$workflow")" = false ]] || fail 'checkout keeps credentials'

while IFS= read -r uses; do
	[[ "$uses" =~ ^(actions/checkout|actions/upload-artifact|github/codeql-action/upload-sarif|ossf/scorecard-action|step-security/harden-runner)@[0-9a-f]{40}$ ]] \
		|| fail "action not approved or not pinned by SHA: $uses"
done < <(yq '.jobs.analysis.steps[].uses' "$workflow")

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'scorecard.yml checks passed'
