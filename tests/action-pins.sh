#!/usr/bin/env bash
# Checks how the shared workflows here pin this repository's own composite
# actions. A workflow called from another repository cannot use a relative
# ./actions/... path, which would resolve in the caller's checkout, so it pins
# Cacti/.github/actions/<name>@<sha>. This check requires:
#   - every such reference to use a full commit SHA;
#   - all of them to use the same SHA;
#   - that SHA to be an ancestor of HEAD, so it is a commit on this
#     repository's history and not a fork or an unmerged branch.
# When actions/ changed after the pinned commit it prints a warning, not a
# failure: the pin can only move to a commit that is already on main, so the
# bump is a follow-up pull request (see "Bumping the internal action pins" in
# docs/actions.md). Needs bash and git with full history (fetch-depth: 0).
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

shopt -s nullglob
files=("$root"/.github/workflows/*.yml "$root"/actions/*/action.yml)
pins=$(grep -hoE 'Cacti/\.github/actions/[^@[:space:]]+@[^[:space:]]+' "${files[@]}" | sort -u || true)
if [ -z "$pins" ]; then
	echo 'no internal action pins'
	exit 0
fi

while IFS= read -r pin; do
	[[ "$pin" =~ @[0-9a-f]{40}$ ]] || fail "not pinned by a full commit SHA: $pin"
	name=${pin#Cacti/.github/actions/}
	name=${name%@*}
	[ -f "$root/actions/$name/action.yml" ] || fail "no such action: actions/$name"
done <<< "$pins"

shas=$(while IFS= read -r pin; do echo "${pin##*@}"; done <<< "$pins" | sort -u)
[ "$(wc -l <<< "$shas")" -eq 1 ] || fail "the internal action pins use different commits: $(tr '\n' ' ' <<< "$shas")"

if [ "$(git -C "$root" rev-parse --is-shallow-repository)" = true ]; then
	fail 'the checkout is shallow; the ancestry check needs fetch-depth: 0'
else
	while IFS= read -r sha; do
		[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || continue
		if ! git -C "$root" cat-file -e "$sha^{commit}" 2> /dev/null; then
			fail "pinned commit $sha is not in this repository"
		elif ! git -C "$root" merge-base --is-ancestor "$sha" HEAD; then
			fail "pinned commit $sha is not an ancestor of HEAD"
		else
			while IFS= read -r name; do
				if ! git -C "$root" diff --quiet "$sha" HEAD -- "actions/$name"; then
					echo "::warning::actions/$name changed after the pinned commit ${sha:0:12}; bump the internal action pins in a follow-up pull request once this change is on main (docs/actions.md)"
				fi
			done < <(sed -E 's#Cacti/\.github/actions/([^@]+)@.*#\1#' <<< "$pins" | sort -u)
		fi
	done <<< "$shas"
fi

if [ "$failures" -gt 0 ]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'internal action pin checks passed'
