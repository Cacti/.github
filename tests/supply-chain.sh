#!/usr/bin/env bash
# Checks .github/workflows/supply-chain.yml: actions are pinned by commit SHA
# and images by digest, dependency review and npm audit use fail_on_severity,
# and the "Validate inputs" step accepts good inputs and rejects malformed
# ones. Needs bash and mikefarah yq v4.
set -euo pipefail

workflow="$(dirname "$0")/../.github/workflows/supply-chain.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[[ "$(yq '.permissions | to_entries | map(.key + "=" + .value) | join(",")' "$workflow")" = contents=read ]] || fail 'workflow permissions are not contents: read'
[[ "$(yq '.jobs.supply-chain | has("permissions")' "$workflow")" = false ]] || fail 'the job widens its permissions'
while IFS= read -r uses; do
	[[ "$uses" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$ ]] || fail "action not pinned by SHA: $uses"
done < <(yq '.jobs.*.steps[] | select(has("uses")) | .uses' "$workflow")
runs=$(yq '.jobs.*.steps[].run | select(. != null)' "$workflow")
[[ "$(grep -c 'docker run' <<< "$runs")" = "$(grep -cE '^ *[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64} ' <<< "$runs")" ]] || fail 'a docker run image is not pinned by digest'
# shellcheck disable=SC2016
[[ "$(yq '.jobs.supply-chain.steps[] | select(.name == "Find lockfiles") | .run' "$workflow" | grep -c '"$exclude" >')" = 3 ]] || fail 'a lockfile list does not exclude vendor directories'
[[ "$(yq '.jobs.supply-chain.steps[] | select(.name == "Checkout") | .with.persist-credentials' "$workflow")" = false ]] || fail 'checkout keeps credentials'
# shellcheck disable=SC2016
[[ "$(yq '.jobs.supply-chain.steps[] | select(.name == "Dependency review") | .with.fail-on-severity' "$workflow")" = '${{ inputs.fail_on_severity }}' ]] || fail 'dependency review ignores fail_on_severity'
[[ "$(yq '.on.workflow_call.inputs.fail_on_severity.default' "$workflow")" = high ]] || fail 'fail_on_severity does not default to high'

script=$(yq '.jobs.supply-chain.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[[ -n "$script" ]] || { echo 'FAIL: no Validate inputs step'; exit 1; }

# check <expected status> NAME=value...: runs the step with the defaults
# below overridden and compares the exit status (0 or nonzero).
check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" FAIL_ON_SEVERITY=high AUDIT_IGNORE= "$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

check 0
for level in low moderate critical; do
	check 0 FAIL_ON_SEVERITY=$level
done
check 0 AUDIT_IGNORE='GHSA-abcd-1234-wxyz not reachable: SAML login is disabled'
check 0 AUDIT_IGNORE=$'PKSA-abcd-efgh-1234 dev-only test fixture\n\nCVE-2026-12345 fixed upstream, release pending\n'

for level in '' medium HIGH 'high ' $'high\nlow'; do
	check 1 FAIL_ON_SEVERITY="$level"
done
for bad in 'GHSA-abcd-1234-wxyz' 'GHSA-abcd-1234-wxyz ' 'ghsa-abcd-1234-wxyz reason' 'GHSA-abcd-1234 reason' \
	'CVE-26-1 reason' 'symfony/http-client reason' $'GHSA-abcd-1234-wxyz ok\nbogus' $'GHSA-abcd-1234-wxyz a\tb'; do
	check 1 AUDIT_IGNORE="$bad"
done

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'supply-chain.yml checks passed'
