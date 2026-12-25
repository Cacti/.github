#!/usr/bin/env bash
# Runs the input checks of the composite actions under actions/ against
# accepted and rejected values. Needs bash and mikefarah yq v4.
set -euo pipefail

root="$(dirname "$0")/.."
failures=0

fail() {
	echo "FAIL: $1"
	failures=$((failures + 1))
}

# step <action> <step name>: prints the step's run script.
step() {
	yq ".runs.steps[] | select(.name == \"$2\") | .run" "$root/actions/$1/action.yml"
}

# check <expected status> <script> NAME=value...: runs the script with the
# given environment and compares the exit status (0 or nonzero).
check() {
	local expected=$1 script=$2 status=0
	shift 2
	env -i PATH="$PATH" "$@" bash -e -c "$script" > /dev/null 2>&1 || status=$?
	if [[ "$expected" = 0 ]] && [[ "$status" != 0 ]]; then
		fail "rejected: $*"
	elif [[ "$expected" != 0 ]] && [[ "$status" = 0 ]]; then
		fail "accepted: $*"
	fi
}

php=$(step setup-php-composer 'Validate inputs')
[[ -n "$php" ]] || fail 'setup-php-composer has no Validate inputs step'
check 0 "$php" PHP_VERSION=8.4 COMPOSER_VERSION=2.10.3 COVERAGE=none
check 0 "$php" PHP_VERSION=8.6 COMPOSER_VERSION=2.10.3 COVERAGE=xdebug
for bad in 'PHP_VERSION=latest' 'PHP_VERSION=8.4;id' 'COMPOSER_VERSION=2' 'COMPOSER_VERSION=2.10.3 x' 'COVERAGE=yes'; do
	check 1 "$php" PHP_VERSION=8.4 COMPOSER_VERSION=2.10.3 COVERAGE=none "$bad"
done

# Only the directory check runs here: cut each script at its first blank line.
for action in setup-cacti-database install-cacti; do
	script=$(yq '.runs.steps[0].run' "$root/actions/$action/action.yml" | sed '/^$/q')
	check 0 "$script" CACTI_DIRECTORY=cacti
	check 0 "$script" CACTI_DIRECTORY=build/cacti
	for bad in '' '/etc' '../cacti' 'cacti/../..' '-x'; do
		check 1 "$script" CACTI_DIRECTORY="$bad"
	done
done

# The PHP guard: the paragraph that starts at "# PHP must be installed".
nophp=$(mktemp -d)
withphp=$(mktemp -d)
for tool in bash env; do
	ln -s "$(command -v "$tool")" "$nophp/$tool"
done
cp -P "$nophp"/* "$withphp"/
printf '#!/bin/sh\n' > "$withphp/php"
chmod +x "$withphp/php"
for action in setup-cacti-database install-cacti; do
	guard=$(yq '.runs.steps[0].run' "$root/actions/$action/action.yml" | sed -n '/^# PHP must be installed/,/^$/p')
	[[ -n "$guard" ]] || { fail "$action has no PHP guard"; continue; }
	status=0
	out=$(env -i PATH="$nophp" bash -e -c "$guard" 2>&1) || status=$?
	[[ "$status" != 0 ]] || fail "$action accepted a missing php"
	[[ "$out" == *'php is not on PATH'* ]] || fail "$action gave no clear error for a missing php: $out"
	env -i PATH="$withphp" bash -e -c "$guard" > /dev/null 2>&1 || fail "$action rejected an installed php"
done
rm -rf "$nophp" "$withphp"

if [[ "$failures" -gt 0 ]]; then
	echo "$failures check(s) failed"
	exit 1
fi
echo 'action input checks passed'
