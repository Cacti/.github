#!/usr/bin/env bash
# Checks .github/workflows/osv-code-scanning.yml: contents: read at the top,
# security-events: write only on its one job, actions pinned by commit SHA and
# images by digest, no kept checkout credentials, no upload from fork pull
# requests, and the "Validate inputs" step accepting good inputs and rejecting
# malformed ones. Needs bash and mikefarah yq v4.
set -euo pipefail

workflow="$(dirname "$0")/../.github/workflows/osv-code-scanning.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[[ "$(yq '.on | keys | join(",")' "$workflow")" = workflow_call ]] || fail 'triggers other than workflow_call'
[[ "$(yq '.permissions | to_entries | map(.key + "=" + .value) | join(",")' "$workflow")" = contents=read ]] || fail 'workflow permissions are not contents: read'
[[ "$(yq '.jobs | keys | join(",")' "$workflow")" = osv-sarif ]] || fail 'jobs other than osv-sarif'
[[ "$(yq '.jobs.osv-sarif.permissions | to_entries | map(.key + "=" + .value) | sort | join(",")' "$workflow")" = contents=read,security-events=write ]] || fail 'job permissions are not contents: read and security-events: write'
[[ "$(yq '.jobs.osv-sarif.timeout-minutes' "$workflow")" != null ]] || fail 'no job timeout'
[[ "$(yq '.jobs.osv-sarif.if' "$workflow")" == *'head.repo.full_name == github.repository'* ]] || fail 'fork pull requests are not skipped'
while IFS= read -r uses; do
	[[ "$uses" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$ ]] || fail "action not pinned by SHA: $uses"
done < <(yq '.jobs.*.steps[] | select(has("uses")) | .uses' "$workflow")
runs=$(yq '.jobs.*.steps[].run | select(. != null)' "$workflow")
[[ "$(grep -c 'docker run' <<< "$runs")" = "$(grep -cE '^ *[a-z0-9./-]+:[A-Za-z0-9._-]+@sha256:[0-9a-f]{64} ' <<< "$runs")" ]] || fail 'a docker run image is not pinned by digest'
[[ "$(yq '.jobs.osv-sarif.steps[] | select(.name == "Checkout") | .with.persist-credentials' "$workflow")" = false ]] || fail 'checkout keeps credentials'
# shellcheck disable=SC2016
[[ "$(yq '.jobs.osv-sarif.steps[] | select(.name == "Upload to code scanning") | .with.category' "$workflow")" = '${{ inputs.category }}' ]] || fail 'the upload ignores category'

script=$(yq '.jobs.osv-sarif.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[[ -n "$script" ]] || { echo 'FAIL: no Validate inputs step'; exit 1; }

# check <expected status> NAME=value...: runs the step and compares the exit
# status (0 or nonzero).
check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" CATEGORY=osv-scanner "$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

check 0
check 0 CATEGORY=osv-scanner/composer
for bad in '' ' x' 'a b' '-x' 'a;id' $'osv\nx' "$(printf 'a%.0s' {1..101})"; do
	check 1 CATEGORY="$bad"
done

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'osv-code-scanning.yml checks passed'
