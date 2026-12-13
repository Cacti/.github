#!/usr/bin/env bash
# Checks .github/workflows/image-digests.yml: read-only contents at the top,
# issues: write only on the report job, no checkout credentials, actions
# pinned by SHA, no expression expanded inside a run script, and runs the
# Python tests for scripts/check_image_digests.py against a fake registry.
# Needs bash, python3 and mikefarah yq v4.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
workflow="$root/.github/workflows/image-digests.yml"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

[ "$(yq '.on | keys | sort | join(",")' "$workflow")" = schedule,workflow_dispatch ] || fail 'triggers other than schedule and workflow_dispatch'
[ "$(yq '.permissions | to_entries | map(.key + "=" + .value) | join(",")' "$workflow")" = contents=read ] || fail 'workflow permissions are not contents: read'
[ "$(yq '.jobs.check | has("permissions")' "$workflow")" = false ] || fail 'the check job widens its permissions'
[ "$(yq '.jobs.report.permissions | to_entries | map(.key + "=" + .value) | join(",")' "$workflow")" = issues=write ] || fail 'the report job has permissions other than issues: write'
[ "$(yq '[.jobs.report.steps[] | select(has("uses"))] | length' "$workflow")" = 0 ] || fail 'the report job runs an action'
[ "$(yq '.concurrency.group' "$workflow")" != null ] || fail 'no concurrency group'
for job in check report; do
	[ "$(yq ".jobs.$job.timeout-minutes" "$workflow")" != null ] || fail "$job has no timeout"
done
while IFS= read -r uses; do
	[[ "$uses" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+@[0-9a-f]{40}$ ]] || fail "action not pinned by SHA: $uses"
done < <(yq '.jobs.*.steps[] | select(has("uses")) | .uses' "$workflow")
[ "$(yq '[.jobs.*.steps[] | select(.uses == "actions/checkout*") | select(.with.persist-credentials != false)] | length' "$workflow")" = 0 ] || fail 'a checkout keeps credentials'
[ "$(yq '[.jobs.*.steps[] | select(.env.GH_TOKEN != null) | .name] | join(",")' "$workflow")" = 'Open, update or close the issue' ] || fail 'the token reaches another step'
# shellcheck disable=SC2016
if grep -q '\${{' <(yq '.jobs.*.steps[].run | select(. != null)' "$workflow"); then
	fail 'a run script expands an expression directly instead of through env'
fi

# The report step with a stand-in gh: FAKE_ISSUE is the open issue the
# lookup returns, and every other call is recorded.
report=$(yq '.jobs.report.steps[] | select(.name == "Open, update or close the issue") | .run' "$workflow")
tmp=$(mktemp -d)
cat > "$tmp/gh" <<-'EOF'
#!/usr/bin/env bash
if [ "$1" = api ]; then
	# Only open issues created by this workflow's bot, matched by title.
	[[ " $* " == *' creator=github-actions[bot] '* && " $* " == *' state=open '* \
		&& "$*" == *'.pull_request == null and .title == '* ]] || { echo "unexpected lookup: $*" >&2; exit 3; }
	printf '%s' "$FAKE_ISSUE"
else
	printf '%s\n' "$*" >> "$GH_CALLS"
fi
EOF
chmod +x "$tmp/gh"
# Usage: report_calls <stale> <errors> <open issue or ''>; prints the gh calls.
report_calls() {
	: > "$tmp/calls"
	env -i PATH="$tmp:$PATH" RUNNER_TEMP="$tmp" GH_CALLS="$tmp/calls" GH_REPO=Cacti/.github RUN_URL=https://example.test/run \
		STALE="$1" ERRORS="$2" FAKE_ISSUE="$3" BODY='| table |' bash -e -c "$report" > /dev/null 2>&1 || echo 'step failed'
	cut -d ' ' -f 1-3 "$tmp/calls"
}
[ "$(report_calls 1 0 '')" = 'issue create --title' ] || fail "stale, no issue: $(report_calls 1 0 '')"
[ "$(report_calls 2 1 7)" = 'issue edit 7' ] || fail "stale and lookup errors, open issue: $(report_calls 2 1 7)"
[ "$(report_calls 0 1 '')" = 'step failed' ] || fail 'lookup errors alone did not fail the run'
[ "$(report_calls 0 1 7)" = 'step failed' ] || fail 'lookup errors alone touched the issue'
[ "$(report_calls 0 0 7)" = 'issue close 7' ] || fail "all current, open issue: $(report_calls 0 0 7)"
[ -z "$(report_calls 0 0 '')" ] || fail "all current, no issue: $(report_calls 0 0 '')"
[ "$(report_calls '' 0 '')" = 'step failed' ] || fail 'missing counts were accepted'
report_calls 1 0 '' > /dev/null
grep -q 'https://example.test/run' "$tmp/issue.md" 2> /dev/null || fail 'the issue body does not link the run'
rm -rf "$tmp"

# The check step with a stand-in script: its exit status gate, the counts and
# the multiline body it hands to the report job.
check_run=$(yq '.jobs.check.steps[] | select(.name == "Check the digests") | .run' "$workflow")
tmp=$(mktemp -d)
mkdir -p "$tmp/repo/scripts"
# Usage: check_outputs <exit status of the stand-in>; prints the outputs or 'step failed'.
check_outputs() {
	cat > "$tmp/repo/scripts/check_image_digests.py" <<-PY
	import sys
	args = dict(zip(sys.argv[1::2], sys.argv[2::2]))
	open(args['--json'], 'w').write('{"stale": [1, 2], "errors": [1], "current": []}')
	open(args['--markdown'], 'w').write('| a |\n| b |\n')
	sys.exit($1)
	PY
	: > "$tmp/output"
	(cd "$tmp/repo" && env -i PATH="$PATH" RUNNER_TEMP="$tmp" GITHUB_OUTPUT="$tmp/output" GITHUB_STEP_SUMMARY="$tmp/summary" \
		bash -e -c "$check_run" > /dev/null 2>&1) || { echo 'step failed'; return; }
	sed -E 's/^EOF_[0-9a-f]{32}$/EOF/; s/^body<<EOF_[0-9a-f]{32}$/body<<EOF/' "$tmp/output" | tr '\n' '|'
}
[ "$(check_outputs 0)" = 'stale=2|errors=1|body<<EOF|| a ||| b ||EOF|' ] || fail "check outputs: $(check_outputs 0)"
[ "$(check_outputs 1)" = 'stale=2|errors=1|body<<EOF|| a ||| b ||EOF|' ] || fail 'a lookup failure (exit 1) did not still report'
[ "$(check_outputs 2)" = 'step failed' ] || fail 'a crash (exit 2) was reported as a result'
rm -rf "$tmp"

PYTHONDONTWRITEBYTECODE=1 python3 "$root/tests/python/test_image_digests.py" || fail 'Python tests for check_image_digests.py'

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'image-digests.yml checks passed'
