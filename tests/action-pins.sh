#!/usr/bin/env bash
# Checks how the shared workflows here pin this repository's own composite
# actions. A workflow called from another repository cannot use a relative
# ./actions/... path, which would resolve in the caller's checkout, so it pins
# Cacti/.github/actions/<name>@<sha>. This check requires:
#   - every such reference to use a full commit SHA;
#   - all of them to use the same SHA;
#   - that SHA to be an ancestor of the base branch (origin/main, or the pull
#     request base), not of HEAD: a pull request's merge ref contains its own
#     commits, which are not on main after a squash merge;
#   - each pinned action to exist at that commit.
# When actions/ changed after the pinned commit it prints a warning, not a
# failure: the pin can only move to a commit that is already on main, so the
# bump is a follow-up pull request (see "Bumping the internal action pins" in
# docs/actions.md). Needs bash and git with full history (fetch-depth: 0)
# and the base branch as a remote-tracking ref.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

shopt -s nullglob
files=("$root"/.github/workflows/*.yml "$root"/actions/*/action.yml)
# GitHub matches owner and repository names case-insensitively.
pins=$(grep -hoiE 'cacti/\.github/actions/[^@[:space:]]+@[^[:space:]]+' "${files[@]}" | sort -u || true)
if [[ -z "$pins" ]]; then
	echo 'no internal action pins'
	exit 0
fi

while IFS= read -r pin; do
	[[ "$pin" =~ @[0-9a-f]{40}$ ]] || fail "not pinned by a full commit SHA: $pin"
	[[ "$pin" == Cacti/.github/actions/* ]] || fail "not spelled Cacti/.github: $pin"
	name=${pin#*/.github/actions/}
	name=${name%@*}
	[[ -f "$root/actions/$name/action.yml" ]] || fail "no such action: actions/$name"
done <<< "$pins"

shas=$(while IFS= read -r pin; do echo "${pin##*@}"; done <<< "$pins" | sort -u)
[[ "$(wc -l <<< "$shas")" -eq 1 ]] || fail "the internal action pins use different commits: $(tr '\n' ' ' <<< "$shas")"

# The base branch: the pull request base in CI, main otherwise. A local
# clone may call the Cacti remote something other than origin.
base_branch=${GITHUB_BASE_REF:-main}
base=''
for remote in origin upstream; do
	if git -C "$root" rev-parse -q --verify "refs/remotes/$remote/$base_branch" > /dev/null; then
		base="refs/remotes/$remote/$base_branch"
		break
	fi
done

if [[ "$(git -C "$root" rev-parse --is-shallow-repository)" = true ]]; then
	fail 'the checkout is shallow; the ancestry check needs fetch-depth: 0'
elif [[ -z "$base" ]]; then
	fail "no origin/$base_branch or upstream/$base_branch ref to check the pins against"
else
	while IFS= read -r sha; do
		[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || continue
		if ! git -C "$root" cat-file -e "$sha^{commit}" 2> /dev/null; then
			fail "pinned commit $sha is not in this repository"
			continue
		elif ! git -C "$root" merge-base --is-ancestor "$sha" "$base"; then
			fail "pinned commit $sha is not on $base_branch"
			continue
		fi
		while IFS= read -r name; do
			if ! git -C "$root" cat-file -e "$sha:actions/$name/action.yml" 2> /dev/null; then
				fail "actions/$name does not exist at the pinned commit $sha"
			elif ! git -C "$root" diff --quiet "$sha" HEAD -- "actions/$name"; then
				echo "::warning::actions/$name changed after the pinned commit ${sha:0:12}; bump the internal action pins in a follow-up pull request once this change is on main (docs/actions.md)"
			fi
		done < <(sed -E 's#^[^/]+/\.github/actions/([^@]+)@.*#\1#' <<< "$pins" | sort -u)
	done <<< "$shas"
fi

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'internal action pin checks passed'
