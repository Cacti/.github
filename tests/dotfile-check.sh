#!/usr/bin/env bash
# Checks the opt-in dotfile-check job of .github/workflows/plugin-ci.yml: it is
# off by default, runs only when dotfile_check is set, loads the script from
# Cacti/.github at workflow_ref, passes the allow list through env, and its
# "Validate inputs" step requires a full SHA. Then runs the Python tests for
# scripts/check_dotfiles.py. Needs bash, git, python3 and mikefarah yq v4.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$root/.github/workflows/plugin-ci.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

# Existing callers must be unaffected: every new input is optional with an
# inert default.
[ "$(yq '.on.workflow_call.inputs.dotfile_check.default' "$workflow")" = false ] || fail 'dotfile_check is not off by default'
for input in dotfile_check dotfile_check_allow workflow_ref; do
	[ "$(yq ".on.workflow_call.inputs.$input.required" "$workflow")" = false ] || fail "$input is required"
done
[ "$(yq '.on.workflow_call.inputs.dotfile_check_allow.default' "$workflow")" = '' ] || fail 'dotfile_check_allow has a default'
[ "$(yq '.on.workflow_call.inputs.workflow_ref.default' "$workflow")" = '' ] || fail 'workflow_ref has a default'

job='.jobs.dotfile-check'
# shellcheck disable=SC2016
[ "$(yq "$job.if" "$workflow")" = 'inputs.dotfile_check' ] || fail 'dotfile-check does not depend on dotfile_check'
[ "$(yq "$job | has(\"needs\") or has(\"strategy\") or has(\"services\")" "$workflow")" = false ] || fail 'dotfile-check has needs, a matrix or services'
[ "$(yq "$job.timeout-minutes" "$workflow")" != null ] || fail 'dotfile-check has no timeout'
[ "$(yq '[.jobs.*.needs] | flatten | map(select(. == "dotfile-check")) | length' "$workflow")" = 0 ] || fail 'another job needs dotfile-check'
[ "$(yq "$job.steps[0].name" "$workflow")" = 'Validate inputs' ] || fail 'dotfile-check does not validate its inputs first'

shared="$job.steps[] | select(.with.path == \"shared\")"
[ "$(yq "$shared | .with.repository" "$workflow")" = Cacti/.github ] || fail 'the script is not checked out from Cacti/.github'
# shellcheck disable=SC2016
[ "$(yq "$shared | .with.ref" "$workflow")" = '${{ inputs.workflow_ref }}' ] || fail 'the script is not checked out at workflow_ref'
[ "$(yq "$shared | .with.sparse-checkout" "$workflow")" = scripts ] || fail 'the shared checkout is not limited to scripts'
[ "$(yq "[$job.steps[] | select(.uses == \"actions/checkout*\") | select(.with.persist-credentials != false)] | length" "$workflow")" = 0 ] || fail 'a dotfile-check checkout keeps credentials'

check="$job.steps[] | select(.name == \"Check the plugin's .gitignore and .gitattributes\")"
# shellcheck disable=SC2016
[ "$(yq "$check | .run" "$workflow")" = 'python3 -P -m scripts.check_dotfiles --allow="$DOTFILE_CHECK_ALLOW" plugin' ] || fail 'the check command changed'
# shellcheck disable=SC2016
[ "$(yq "$check | .env.DOTFILE_CHECK_ALLOW" "$workflow")" = '${{ inputs.dotfile_check_allow }}' ] || fail 'the allow list is not passed through env'
# shellcheck disable=SC2016
! grep -qF '${{' <<< "$(yq "$job.steps[].run" "$workflow")" || fail 'an expression is expanded inside a dotfile-check run script'

script=$(yq "$job.steps[] | select(.name == \"Validate inputs\") | .run" "$workflow")
sha=0123456789012345678901234567890123456789
validate() {
	env -i PATH="$PATH" "$@" bash -e -c "$script" > /dev/null 2>&1
}
validate WORKFLOW_REF=$sha || fail 'rejected a full SHA'
for ref in '' main 0123456 ABCDEF0123ABCDEF0123ABCDEF0123ABCDEF0123 "$sha"$'\n'x; do
	! validate WORKFLOW_REF="$ref" || fail "accepted workflow_ref=$ref"
done

PYTHONDONTWRITEBYTECODE=1 python3 "$root/tests/python/test_check_dotfiles.py" || fail 'Python tests for scripts/check_dotfiles.py'

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'dotfile-check checks passed'
