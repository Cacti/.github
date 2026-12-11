#!/usr/bin/env bash
# Checks .github/workflows/i18n-validation.yml: tools_ref is required and has
# no default, the shared scripts are checked out at tools_ref, and the
# "Validate inputs" step accepts good inputs and rejects malformed ones.
# Needs bash and mikefarah yq v4.
set -euo pipefail

workflow="$(dirname "$0")/../.github/workflows/i18n-validation.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[ "$(yq '.on.workflow_call.inputs.tools_ref.required' "$workflow")" = true ] || fail 'tools_ref is not required'
[ "$(yq '.on.workflow_call.inputs.tools_ref | has("default")' "$workflow")" = false ] || fail 'tools_ref has a default'
# shellcheck disable=SC2016
[ "$(yq '.jobs.validate-i18n.steps[] | select(.with.path == ".cacti-i18n-tools") | .with.ref' "$workflow")" = '${{ inputs.tools_ref }}' ] || fail 'the i18n tools are not checked out at tools_ref'

script=$(yq '.jobs.validate-i18n.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[ -n "$script" ] || { echo 'FAIL: no Validate inputs step'; exit 1; }

sha=0123456789012345678901234567890123456789

# check <expected status> NAME=value...: runs the step with the defaults
# below overridden and compares the exit status (0 or nonzero).
check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" PO_GLOB='locales/po/*.po' POT_PATH=locales/po/cacti.pot INPUT_BASE= TOOLS_REF=$sha \
		"$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [ "$expected" = 0 ] && [ "$status" != 0 ]; then
		fail "rejected: $*"
	elif [ "$expected" != 0 ] && [ "$status" = 0 ]; then
		fail "accepted: $*"
	fi
}

check 0
check 0 INPUT_BASE=$sha POT_PATH=locales/po/thold.pot PO_GLOB='po/*.po'
check 0 INPUT_BASE=origin/develop

for ref in develop release/1.2.31 0123456 ABCDEF0123ABCDEF0123ABCDEF0123ABCDEF0123 "$sha"$'\n'x ''; do
	check 1 TOOLS_REF="$ref"
done
for bad in PO_GLOB=../x PO_GLOB=/etc/x 'PO_GLOB=-x' POT_PATH=x.po POT_PATH=../a.pot POT_PATH=/a.pot INPUT_BASE=-x INPUT_BASE=a..b; do
	check 1 "$bad"
done

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'i18n-validation.yml checks passed'
