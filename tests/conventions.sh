#!/usr/bin/env bash
# Checks the layout that README.md describes: every reusable workflow
# .github/workflows/<name>.yml, except workflow-checks.yml itself, has
# docs/<name>.md and tests/<name>.sh, and every composite action
# actions/<name>/action.yml is covered by docs/actions.md and tests/actions.sh.
# Needs bash.
set -euo pipefail

root="$(dirname "$0")/.."
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

shopt -s nullglob

workflows=("$root"/.github/workflows/*.yml "$root"/.github/workflows/*.yaml)
[[ "${#workflows[@]}" -gt 0 ]] || fail 'no workflows found'
for workflow in "${workflows[@]}"; do
	file=$(basename "$workflow")
	name=${file%.*}
	[[ "$file" = "$name.yml" ]] || fail "$file: use the .yml extension"
	[[ "$name" = workflow-checks ]] && continue
	[[ -f "$root/docs/$name.md" ]] || fail "$file has no docs/$name.md"
	[[ -f "$root/tests/$name.sh" ]] || fail "$file has no tests/$name.sh"
done

actions=("$root"/actions/*/)
[[ "${#actions[@]}" -gt 0 ]] || fail 'no composite actions found'
for action in "${actions[@]}"; do
	name=$(basename "$action")
	[[ -f "$action/action.yml" ]] || fail "actions/$name has no action.yml"
	grep -qx -- "## \`$name\`" "$root/docs/actions.md" || fail "docs/actions.md has no ## \`$name\` section"
	grep -qwF -- "$name" "$root/tests/actions.sh" || fail "tests/actions.sh does not check actions/$name"
done

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'repository layout checks passed'
