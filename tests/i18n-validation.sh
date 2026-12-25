#!/usr/bin/env bash
# Checks .github/workflows/i18n-validation.yml: tools_ref is required and has
# no default, the shared scripts are checked out at tools_ref, and the
# "Validate inputs" step accepts good inputs and rejects malformed ones.
# Needs bash, git, GNU xargs and mikefarah yq v4.
set -euo pipefail

workflow="$(dirname "$0")/../.github/workflows/i18n-validation.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[[ "$(yq '.on.workflow_call.inputs.tools_ref.required' "$workflow")" = true ]] || fail 'tools_ref is not required'
[[ "$(yq '.on.workflow_call.inputs.tools_ref | has("default")' "$workflow")" = false ]] || fail 'tools_ref has a default'
# shellcheck disable=SC2016
[[ "$(yq '.jobs.validate-i18n.steps[] | select(.with.path == ".cacti-i18n-tools") | .with.ref' "$workflow")" = '${{ inputs.tools_ref }}' ]] || fail 'the i18n tools are not checked out at tools_ref'

script=$(yq '.jobs.validate-i18n.steps[] | select(.name == "Validate inputs") | .run' "$workflow")
[[ -n "$script" ]] || { echo 'FAIL: no Validate inputs step'; exit 1; }

sha=0123456789012345678901234567890123456789

# check <expected status> NAME=value...: runs the step with the defaults
# below overridden and compares the exit status (0 or nonzero).
check() {
	local expected=$1 status=0
	shift
	env -i PATH="$PATH" PO_GLOB='locales/po/*.po' POT_PATH=locales/po/cacti.pot INPUT_BASE= TOOLS_REF=$sha \
		"$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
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

# The changed-file list is NUL-delimited, so a catalog whose name contains a
# space reaches msgfmt and audit_po.py as one argument. Runs "Identify changed catalogs and
# template" in a scratch repository, then the msgfmt and audit steps with
# stand-ins that record their arguments. Needs git and GNU xargs.
identify=$(yq '.jobs.validate-i18n.steps[] | select(.name == "Identify changed catalogs and template") | .run' "$workflow")
msgfmt_run=$(yq '.jobs.validate-i18n.steps[] | select(.name == "Run msgfmt syntax and format-string check") | .run' "$workflow")
audit_run=$(yq '.jobs.validate-i18n.steps[] | select(.name == "Run HTML and placeholder audit on changed .po entries") | .run' "$workflow")
if xargs -0 -a /dev/null true 2> /dev/null; then
	tmp=$(mktemp -d)
	repo="$tmp/repo"
	mkdir -p "$repo/locales/po" "$tmp/bin" "$tmp/runner"
	git -C "$repo" init -q
	git -C "$repo" -c user.name=t -c user.email=t@example.invalid commit -q --allow-empty -m base
	base=$(git -C "$repo" rev-parse HEAD)
	printf 'msgid ""\nmsgstr ""\n' > "$repo/locales/po/pt BR.po"
	printf 'msgid ""\nmsgstr ""\n' > "$repo/locales/po/de.po"
	git -C "$repo" add locales
	git -C "$repo" -c user.name=t -c user.email=t@example.invalid commit -q -m catalogs
	: > "$tmp/output"
	(cd "$repo" && env -i PATH="$PATH" RUNNER_TEMP="$tmp/runner" GITHUB_OUTPUT="$tmp/output" EVENT_NAME=pull_request \
		INPUT_BASE="$base" PR_BASE_SHA= PUSH_BEFORE= PO_GLOB='locales/po/*.po' POT_PATH=locales/po/cacti.pot \
		bash -e -c "$identify" > /dev/null) || fail 'the identify step failed'
	grep -qx 'po_count=2' "$tmp/output" || fail "changed catalogs not counted as 2: $(tr '\n' ' ' < "$tmp/output")"
	grep -qx 'pot_changed=0' "$tmp/output" || fail 'an unchanged template was counted'
	list=$(sed -n 's/^list=//p' "$tmp/output")
	[[ "$(tr '\0' '\n' < "$list" | sort | tr '\n' '|')" = 'locales/po/de.po|locales/po/pt BR.po|' ]] || fail 'the changed list is not NUL-delimited paths'

	# Records the argument count and the last argument of each call.
	cat > "$tmp/bin/msgfmt" <<-'EOF'
	#!/usr/bin/env bash
	printf '%s\n' "$#:${*: -1}" >> "$MSGFMT_CALLS"
	EOF
	chmod +x "$tmp/bin/msgfmt"
	(cd "$repo" && env -i PATH="$tmp/bin:$PATH" MSGFMT_CALLS="$tmp/calls" CHANGED="$list" bash -e -c "$msgfmt_run") || fail 'the msgfmt step failed'
	# Six arguments: -c -v -o /dev/null -- and one catalog. One catalog per
	# call matters, since msgfmt merges several catalogs into one.
	grep -qx '6:locales/po/pt BR.po' "$tmp/calls" || fail "msgfmt did not get the spaced name as one argument: $(cat "$tmp/calls" 2> /dev/null)"

	# The audit takes every catalog in one call; a repository copy of
	# audit_po.py takes precedence, so a stand-in records its arguments.
	mkdir -p "$repo/tests/tools"
	printf 'import sys\nopen(sys.argv[0] + ".args", "w").write("|".join(sorted(sys.argv[1:])))\n' > "$repo/tests/tools/audit_po.py"
	(cd "$repo" && env -i PATH="$PATH" BASE= CHANGED="$list" bash -e -c "$audit_run") || fail 'the audit step failed'
	[[ "$(cat "$repo/tests/tools/audit_po.py.args" 2> /dev/null)" = 'locales/po/de.po|locales/po/pt BR.po' ]] \
		|| fail "audit_po.py did not get the spaced name as one argument: $(cat "$repo/tests/tools/audit_po.py.args" 2> /dev/null)"
	rm -rf "$tmp"
elif [[ -n "${CI:-}" ]]; then
	fail 'the changed-list test needs GNU xargs'
else
	echo 'SKIP: the changed-list test needs GNU xargs'
fi

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'i18n-validation.yml checks passed'
