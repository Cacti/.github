#!/usr/bin/env bash
# Runs the tests for scripts/compose_prompt.py and the plugin section of the
# security review prompt, prompts/security-review-plugin.md. Needs bash and
# python3. Set CACTI_CORE_DIR to a Cacti clone, and optionally CACTI_CORE_REF
# to a revision in it (default HEAD), to also check that the core functions
# the section names exist there.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
python3 "$root/tests/python/test_compose_prompt.py"
echo 'security-review-plugin checks passed'
