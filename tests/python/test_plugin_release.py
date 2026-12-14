# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Tests for scripts/plugin_release.py.

The fixtures under tests/fixtures/plugin-release are trimmed copies of the
plugin releases that motivated each check: a compat beyond the next Cacti
release, wmi 2.0 (compat 1.1.4 with PHP 8.2) and npc 4.0 (compat 1.2.1 with
PHP 8.2), floors stated in an INFO comment (flowview), composer.json
(reportit) and the CHANGELOG (maint), the reportit 4.0 README, a patch
release with features and a new table (intropage 5.0.1), breaking changes
under a minor, and weathermap's 3.0 renumbered to 2.2. Each bad fixture has
a corrected twin that must pass.
"""

import base64
import email.message
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts import plugin_release as pr  # noqa: E402

FIXTURES = REPO / "tests" / "fixtures" / "plugin-release"
RELEASES = ({pr.parse_version(v) for v in pr.PINNED_RELEASES}, (1, 2, 31), None)
GIT_ENV = {
    "GIT_AUTHOR_NAME": "Test",
    "GIT_AUTHOR_EMAIL": "test@example.com",
    "GIT_COMMITTER_NAME": "Test",
    "GIT_COMMITTER_EMAIL": "test@example.com",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def run_git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
        check=True,
        capture_output=True,
        env={**os.environ, **GIT_ENV},
    )


class RepoCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        run_git(self.tmp, "init", "-q", "-b", "main")

    def commit(self, fixture, tag=None, message=None, trailer=None):
        """Replace the work tree with a fixture directory and commit it."""
        for child in self.tmp.iterdir():
            if child.name != ".git":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
        # copy, not copy2: fixtures of one checkout share an mtime, and a file
        # of the same size, mtime and reused inode looks unchanged to git's
        # stat cache. Dropping the index makes git hash every file again.
        shutil.copytree(FIXTURES / fixture, self.tmp, dirs_exist_ok=True, copy_function=shutil.copy)
        (self.tmp / ".git" / "index").unlink(missing_ok=True)
        run_git(self.tmp, "add", "-A")
        text = message or f"commit {fixture}"
        if trailer:
            text += f"\n\n{trailer}"
        run_git(self.tmp, "commit", "-q", "--allow-empty", "-m", text)
        if tag:
            run_git(self.tmp, "tag", tag)
        return subprocess.run(
            ["git", "-C", str(self.tmp), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()

    def lint(self, fixture, base=None, tag=None, releases=RELEASES):
        self.commit(fixture)
        base_tree = pr.GitTree(str(self.tmp), base) if base else None
        return pr.lint(pr.GitTree(str(self.tmp), "HEAD"), "INFO", releases, base_tree, tag)


def errors(found, check=None):
    return [f for f in found if f["severity"] == pr.ERROR and (check is None or f["check"] == check)]


def messages(found):
    return "\n".join(f["message"] for f in found)


class VersionTest(unittest.TestCase):
    def test_parse_and_compare(self):
        self.assertEqual(pr.parse_version("v5.0.1"), (5, 0, 1))
        self.assertIsNone(pr.parse_version("5.0-beta"))
        self.assertEqual(pr.vcmp((1, 0), (1, 0, 0)), 0)
        self.assertEqual(pr.bump_level((5, 0), (5, 0, 1)), pr.PATCH)
        self.assertEqual(pr.bump_level((5, 0, 1), (5, 1)), pr.MINOR)
        self.assertEqual(pr.bump_level((2, 1), (3, 0)), pr.MAJOR)

    def test_compat_floor_reads_both_forms(self):
        self.assertEqual(pr.compat_floor("1.2.29"), ((1, 2, 29), False))
        self.assertEqual(pr.compat_floor(">=1.2.24 <1.4"), ((1, 2, 24), True))
        self.assertEqual(pr.compat_floor("1.2.x"), (None, False))

    def test_php_table_maps_each_floor_to_the_first_supporting_release(self):
        self.assertEqual(pr.php_first_cacti((8, 2)), ((8, 2), (1, 2, 23)))
        self.assertEqual(pr.php_first_cacti((8, 6)), ((8, 5), (1, 2, 31)))
        self.assertIsNone(pr.php_first_cacti((7, 2)))


# Guards as the 2026-12-13 plugin releases ship them (setup.php at flowview
# v5.1.2, maint v2.0.1, npc v4.0.1, reportit v4.0.1, wmi v2.0.1, thold v2.0
# and audit v2.0, trimmed to the lines
# that matter). Each tests the PHP version in a helper that install, upgrade
# or check_config call, rather than inline.
REAL_GUARDS = {
    "flowview v5.1.2": (
        (8, 2),
        """function flowview_php_supported(?int $version_id = null): bool {
	return ($version_id ?? PHP_VERSION_ID) >= 80200;
}

// includes/nbar_common.php does not parse before PHP 8.0, so on an older PHP it
// stays unloaded and this file can still report the requirement.
if (PHP_VERSION_ID >= 80000) {
	require_once(__DIR__ . '/includes/nbar_common.php');
}

function plugin_flowview_install(?int $php_version_id = null): bool {
	if (!flowview_php_supported($php_version_id)) {
		$message = flowview_php_unsupported_message($php_version_id);
		cacti_log($message, true, 'FLOWVIEW');

		if (PHP_SAPI !== 'cli') {
			raise_message('flowview_php_version', $message, MESSAGE_LEVEL_ERROR);
		}

		return false;
	}
}
""",
    ),
    "maint v2.0.1": (
        (8, 0),
        """function plugin_maint_install(?int $php_version_id = null): ?bool {
	global $config;

	if (!maint_php_supported($php_version_id)) {
		cacti_log(maint_php_unsupported_message($php_version_id), false, 'MAINT');

		return false;
	}
}

function maint_php_supported(?int $version_id = null): bool {
	return ($version_id ?? PHP_VERSION_ID) >= 80000;
}
""",
    ),
    "npc v4.0.1": (
        (8, 2),
        """function npc_php_supported(?int $version_id = null): bool {
	return ($version_id ?? PHP_VERSION_ID) >= 80200;
}

function plugin_npc_check_config(?int $php_version_id = null) {
	if (!npc_php_supported($php_version_id)) {
		cacti_log(npc_php_unsupported_message($php_version_id), false, 'NPC');

		return false;
	}

	return true;
}
""",
    ),
    "reportit v4.0.1": (
        (8, 1),
        """function reportit_php_supported(?int $version_id = null): bool {
	return ($version_id ?? PHP_VERSION_ID) >= 80100;
}

// lib/funct_compat.php does not parse before PHP 8.1, so on an older PHP it
// stays unloaded and this file can still report the requirement.
if (reportit_php_supported()) {
	require_once(__DIR__ . '/lib/funct_compat.php');
}

function plugin_reportit_install(?int $php_version_id = null): ?bool {
	if (!reportit_php_supported($php_version_id)) {
		$message = reportit_php_unsupported_message($php_version_id);
		cacti_log($message, true, 'REPORTIT');

		return false;
	}
}
""",
    ),
    "wmi v2.0.1": (
        (8, 2),
        """function plugin_wmi_install(?int $php_version_id = null) {
	if (!plugin_wmi_check_config($php_version_id)) {
		return false;
	}

	require_once(__DIR__ . '/includes/database.php');
}

function wmi_php_supported(?int $version_id = null): bool {
	return ($version_id ?? PHP_VERSION_ID) >= 80200;
}

function plugin_wmi_check_config(?int $php_version_id = null): bool {
	if (!wmi_php_supported($php_version_id)) {
		cacti_log(wmi_php_unsupported_message($php_version_id), false, 'WMI');

		return false;
	}

	return true;
}
""",
    ),
    "thold v2.0": (
        (8, 1),
        """function thold_php_supported(?int $version_id = null): bool {
	return ($version_id ?? PHP_VERSION_ID) >= 80100;
}

function plugin_thold_install(bool $upgrade = false, ?int $php_version_id = null): ?bool {
	global $config;

	if (version_compare($config['cacti_version'], '1.2') < 0) {
		return false;
	}

	if (!thold_php_supported($php_version_id)) {
		cacti_log(thold_php_unsupported_message($php_version_id), false, 'THOLD');

		return false;
	}
}

function plugin_thold_check_config(?int $php_version_id = null): bool {
	if (!thold_php_supported($php_version_id)) {
		cacti_log(thold_php_unsupported_message($php_version_id), false, 'THOLD');

		return false;
	}

	plugin_thold_upgrade();

	return true;
}

function thold_check_dependencies(?int $php_version_id = null): bool {
	return thold_php_supported($php_version_id);
}
""",
    ),
    "audit v2.0": (
        (8, 2),
        """if (audit_php_supported()) {
	require_once(__DIR__ . '/includes/database.php');
} else {
	audit_rehome_function_hooks();
}

function audit_php_supported(): bool {
	return ($GLOBALS['audit_test_php_version_id'] ?? PHP_VERSION_ID) >= 80200;
}

function plugin_audit_install(): bool {
	if (!audit_php_supported()) {
		audit_php_unsupported_notice();

		// Cacti keeps the plugin record after a refused install.
		set_config_option('audit_install_incomplete', 'on');

		return false;
	}
}

function audit_is_console_page(string $url): bool {
	return audit_php_supported() && str_contains($url, 'audit.php');
}

function plugin_audit_check_config(): bool {
	if (!audit_php_supported()) {
		audit_php_unsupported_notice();

		return false;
	}

	return true;
}
""",
    ),
}


class FloorTextTest(unittest.TestCase):
    def test_wrapped_list_item_and_test_suite_aside(self):
        text = "* PHP 8.1 or later (the test suite needs PHP 8.2 or later)\n"
        self.assertEqual([f[1] for f in pr.floor_statements(text)], [(8, 1)])

    def test_cacti_floor_is_not_the_plugin_floor(self):
        text = (
            "- PHP 8.0 or later for the plugin code. The Cacti release you run decides\n"
            "  the PHP version you need: Cacti 1.2.32 refuses to start below PHP 8.2 and the\n"
            "  Cacti development branch below PHP 8.3.\n"
        )
        self.assertEqual([f[1] for f in pr.floor_statements(text)], [(8, 0)])
        self.assertEqual(pr.floor_statements("Cacti 1.2.32 requires PHP 8.2 at least.\n"), [])

    def test_requires_with_cacti_first(self):
        text = "Mactrack requires Cacti 1.2.29 or later and PHP 8.2 for its supported runtime and toolchain.\n"
        self.assertEqual([f[1] for f in pr.floor_statements(text)], [(8, 2)])

    def test_ci_matrix_and_fixes_are_not_floors(self):
        for text in (
            "The continuous integration matrix tests PHP 8.2 and later.\n",
            "* issue: Fix PHP 8.2+ compatibility\n",
            "```\nphp 8.4 or later\n```\n",
        ):
            self.assertEqual(pr.floor_statements(text), [], text)

    def test_guard_patterns(self):
        self.assertEqual(
            pr.guard_floor("function plugin_x_check_config() {\n\treturn ($v ?? PHP_VERSION_ID) >= 80100;\n}"),
            ((8, 1), 2),
        )
        self.assertEqual(
            pr.guard_floor("if (version_compare(PHP_VERSION, '8.2', '<')) {\n\tdie('PHP 8.2');\n}"), ((8, 2), 1)
        )
        self.assertIsNone(pr.guard_floor("if (version_compare($config['cacti_version'], '1.2') < 0) {"))

    def test_helper_guards_in_shipped_releases(self):
        for name, (version, text) in REAL_GUARDS.items():
            with self.subTest(name):
                for prefix in ("", "function unrelated_first() {\n\treturn 1;\n}\n\n"):
                    guard = pr.guard_floor(prefix + text)
                    self.assertEqual(guard[0] if guard else None, version)

    def test_helper_that_nothing_calls_is_not_a_guard(self):
        text = "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
        self.assertIsNone(pr.guard_floor(text))

    def test_helper_used_as_a_feature_switch_is_not_a_guard(self):
        text = (
            "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
            "if (x_php_supported()) {\n\trequire_once(__DIR__ . '/lib/compat.php');\n}\n"
        )
        self.assertIsNone(pr.guard_floor(text))

    def test_helper_returned_from_check_config_is_a_guard(self):
        text = (
            "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
            "function plugin_x_check_config() {\n\treturn x_php_supported();\n}\n"
        )
        self.assertEqual(pr.guard_floor(text), ((8, 2), 2))

    def test_helper_called_where_nothing_is_refused_is_not_a_guard(self):
        text = (
            "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
            "function plugin_x_install() {\n\tif (!x_php_supported()) {\n\t\t$note = 'old PHP';\n\t}\n}\n"
        )
        self.assertIsNone(pr.guard_floor(text))

    def test_helper_refused_outside_a_hook_is_not_a_guard(self):
        helper = "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
        for body in (
            "function x_can_use_fast_path() {\n\tif (!x_php_supported()) {\n\t\treturn false;\n\t}\n\treturn true;\n}\n",
            "function x_poller_bottom() {\n\tif (!x_php_supported()) {\n\t\tcacti_log('slow path');\n\t}\n}\n",
        ):
            with self.subTest(body=body):
                self.assertIsNone(pr.guard_floor(helper + body))

    def test_helper_refusal_spellings_in_a_hook(self):
        helper = "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
        for check in (
            "if (x_php_supported() === false) {\n\t\treturn false;\n\t}",
            "if (!(x_php_supported())) {\n\t\treturn false;\n\t}",
            "$ok = x_php_supported();\n\tif (!$ok) {\n\t\treturn false;\n\t}",
            "if (x_php_supported()) {\n\t\treturn true;\n\t}\n\treturn false;",
        ):
            with self.subTest(check=check):
                guard = pr.guard_floor(helper + "function plugin_x_install() {\n\t" + check + "\n}\n")
                self.assertEqual(guard and guard[0], (8, 2))

    def floor(self, text):
        guard = pr.guard_floor(text)
        return guard[0] if guard else None

    SUPPORTED = "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"

    def hook(self, body, name="plugin_x_install"):
        return self.SUPPORTED + "function " + name + "() {\n" + body + "}\n"

    def test_refusal_that_the_helper_result_does_not_control_is_not_a_guard(self):
        cases = {
            "unrelated return false beside a feature switch": (
                "\tif (!function_exists('curl_init')) {\n\t\treturn false;\n\t}\n"
                "\tif (x_php_supported()) {\n\t\trequire_once('a.php');\n\t}\n"
            ),
            "result ignored, a log elsewhere": "\tx_php_supported();\n\tcacti_log('installing');\n",
            "name only in a comment": "\t// x_php_supported() ; return false\n",
            "name only in a block comment": "\t/* if (!x_php_supported()) { return false; } */\n",
            "name only in a string, die elsewhere": "\t$s = 'x_php_supported()';\n\tdie();\n",
            "name only in a heredoc": "\t$s = <<<EOT\nif (!x_php_supported()) { return false; }\nEOT;\n\texit;\n",
            "both branches pass": (
                "\tif (!x_php_supported()) {\n\t\t$a = 1;\n\t} else {\n\t\t$b = 1;\n\t}\n"
                "\tif (!db_table_exists('t')) {\n\t\treturn false;\n\t}\n"
            ),
            "refusal only on a nested path": (
                "\tif (!x_php_supported()) {\n\t\tif ($force) {\n\t\t\treturn false;\n\t\t}\n\t}\n"
            ),
            "refusal inside a closure": (
                "\tif (!x_php_supported()) {\n\t\t$f = function () {\n\t\t\treturn false;\n\t\t};\n\t}\n"
            ),
            "refusal only logged": "\tif (!x_php_supported()) {\n\t\tcacti_log('old PHP');\n\t\traise_message('x');\n\t}\n",
            "stored result never tested": "\t$ok = x_php_supported();\n\tcacti_log('ok');\n\treturn false;\n",
            "stored result overwritten": (
                "\t$ok = x_php_supported();\n\t$ok = true;\n\tif (!$ok) {\n\t\treturn false;\n\t}\n"
            ),
            "refuses only when both fail": "\tif (!x_php_supported() && $strict) {\n\t\treturn false;\n\t}\n",
            "refuses when the helper passes": "\tif (x_php_supported()) {\n\t\treturn false;\n\t}\n",
        }
        for label, body in cases.items():
            with self.subTest(label):
                self.assertIsNone(pr.guard_floor(self.hook(body)))

    def test_refusal_in_code_after_the_hook_is_not_the_hooks(self):
        text = self.hook("\t$ok = x_php_supported();\n") + "if (!$x) {\n\tdie('x');\n}\n"
        self.assertIsNone(pr.guard_floor(text))

    def test_helper_called_through_a_wrapper_is_not_a_guard(self):
        text = (
            self.SUPPORTED
            + "function x_wrap() {\n\treturn !x_php_supported();\n}\n"
            + "function plugin_x_install() {\n\tif (x_wrap()) {\n\t\treturn false;\n\t}\n}\n"
        )
        self.assertIsNone(pr.guard_floor(text))

    def test_function_text_in_comments_strings_and_nested_functions_is_not_a_declaration(self):
        guard = "\tif (!x_php_supported()) {\n\t\treturn false;\n\t}\n"
        for label, body in {
            "comment before the guard": "\t// see function foo() docs\n" + guard,
            "comment after the call": "\t$ok = x_php_supported();\n\t// legacy: function old() removed\n\tif (!$ok) {\n\t\treturn false;\n\t}\n",
            "string before the guard": "\t$s = 'function a(';\n" + guard,
            "double quoted string": '\t$s = "function a(";\n' + guard,
            "nested named function before": "\tfunction inner() {\n\t\treturn 1;\n\t}\n" + guard,
            "nested named function after": guard + "\tfunction inner() {}\n",
            "closure before": "\t$f = function () {\n\t\treturn false;\n\t};\n" + guard,
            "attribute is not a comment": "\t#[Attr]\n" + guard,
            "hash comment": "\t# function foo() {\n" + guard,
        }.items():
            with self.subTest(label):
                guard_found = pr.guard_floor(self.hook(body))
                self.assertEqual(guard_found and guard_found[0], (8, 2))

    def test_function_declared_in_a_comment_does_not_end_the_hook(self):
        text = self.hook(
            "\t$ok = x_php_supported();\n\t/* function other() { */\n\tif (!$ok) {\n\t\treturn false;\n\t}\n"
        )
        self.assertEqual(self.floor(text), (8, 2))

    def test_check_config_returning_the_helper_is_a_guard_but_not_negated(self):
        for body, expected in (
            ("\treturn x_php_supported();\n", (8, 2)),
            ("\treturn (bool) x_php_supported();\n", (8, 2)),
            ("\treturn x_php_supported() && db_table_exists('t');\n", (8, 2)),
            ("\treturn !x_php_supported();\n", None),
            ("\treturn x_php_supported() || $force;\n", None),
            ("\t$ok = x_php_supported();\n\treturn true;\n", None),
        ):
            with self.subTest(body=body):
                guard = pr.guard_floor(self.hook(body, "plugin_x_check_config"))
                self.assertEqual(guard and guard[0], expected)

    def test_returning_the_helper_from_install_or_a_plain_function_is_not_a_guard(self):
        for name in ("plugin_x_poller_bottom", "x_is_ready"):
            with self.subTest(name):
                self.assertIsNone(pr.guard_floor(self.hook("\treturn x_php_supported();\n", name)))

    def test_bare_return_refuses_only_in_check_config_that_returns_true(self):
        check = "\tif (!x_php_supported()) {\n\t\treturn;\n\t}\n"
        self.assertEqual(self.floor(self.hook(check + "\treturn true;\n", "plugin_x_check_config")), (8, 2))
        self.assertIsNone(pr.guard_floor(self.hook(check, "plugin_x_check_config")))
        self.assertIsNone(pr.guard_floor(self.hook(check + "\treturn true;\n")))

    def test_refusal_forms(self):
        for refusal in ("die('PHP');", "exit(1);", "throw new RuntimeException('PHP');"):
            with self.subTest(refusal):
                body = "\tif (!x_php_supported()) {\n\t\t" + refusal + "\n\t}\n"
                self.assertEqual(self.floor(self.hook(body)), (8, 2))
        single = "\tif (!x_php_supported()) return false;\n"
        self.assertEqual(self.floor(self.hook(single)), (8, 2))
        spelled = "\tif (false === x_php_supported()) {\n\t\tcacti_log('x');\n\t\treturn false;\n\t}\n"
        self.assertEqual(self.floor(self.hook(spelled)), (8, 2))
        either = "\tif ($bad || !x_php_supported()) {\n\t\treturn false;\n\t}\n"
        self.assertEqual(self.floor(self.hook(either)), (8, 2))

    def test_direct_guard_must_refuse_in_the_block_it_controls(self):
        for text in (
            "if (PHP_VERSION_ID < 80200) {\n\t$note = 1;\n}\nif (!$x) {\n\treturn false;\n}\n",
            "if (PHP_VERSION_ID < 80200 && $strict) {\n\treturn false;\n}\n",
            "// if (PHP_VERSION_ID < 80200) { return false; }\n",
            "$s = \"if (version_compare(PHP_VERSION, '8.2', '<')) { die(); }\";\n",
            "function plugin_x_install() {\n\tif (PHP_VERSION_ID < 80200) {\n\t\t$n = 1;\n\t}\n\treturn false;\n}\n",
            "function x_other() {\n\tif (PHP_VERSION_ID < 80200) {\n\t\treturn false;\n\t}\n}\n",
        ):
            with self.subTest(text=text):
                self.assertIsNone(pr.guard_floor(text))
        for text in (
            "function plugin_x_install() {\n\tif (PHP_VERSION_ID < 80200) {\n\t\treturn false;\n\t}\n}\n",
            "if (PHP_VERSION_ID < 80200) die('x');\n",
        ):
            with self.subTest(text=text):
                self.assertEqual(self.floor(text), (8, 2))

    def test_review_false_positives_are_not_guards(self):
        for label, text in {
            "upgrade hook, never called by Cacti": (
                "function plugin_x_upgrade() {\n\tif (PHP_VERSION_ID < 80100) {\n\t\treturn false;\n\t}\n}\n"
                "function plugin_x_check_config() {\n\treturn true;\n}\n"
            ),
            "enable hook, never called by Cacti": (
                "function plugin_x_enable() {\n\tif (PHP_VERSION_ID < 80100) {\n\t\treturn false;\n\t}\n}\n"
            ),
            "top-level return": "if (PHP_VERSION_ID < 80100) {\n\treturn false;\n}\n",
            "top-level returned comparison": "return PHP_VERSION_ID >= 80100;\n",
            "refusal only when an option is on": (
                "function plugin_x_check_config() {\n\tif (read_config_option('x') == 'on') {\n"
                "\t\tif (PHP_VERSION_ID < 80300) {\n\t\t\treturn false;\n\t\t}\n\t}\n\treturn true;\n}\n"
            ),
            "returned comparison under a condition": (
                "function plugin_x_check_config() {\n\tif ($on) {\n\t\treturn PHP_VERSION_ID >= 80300;\n\t}\n"
                "\treturn true;\n}\n"
            ),
            "throw caught in the hook": (
                "function plugin_x_install() {\n\ttry {\n\t\tif (PHP_VERSION_ID < 80100) {\n"
                "\t\t\tthrow new Exception('old');\n\t\t}\n\t} catch (Exception $e) {\n\t\tcacti_log('x');\n\t}\n}\n"
            ),
            "negated returned comparison": "function plugin_x_check_config() {\n\treturn !(PHP_VERSION_ID >= 80100);\n}\n",
            "ternary on the comparison": (
                "function plugin_x_check_config() {\n\treturn PHP_VERSION_ID >= 80100 ? false : true;\n}\n"
            ),
            "exit as a variable name": (
                "function plugin_x_check_config() {\n\tif (PHP_VERSION_ID < 80100) {\n\t\t$exit = 1;\n\t}\n"
                "\treturn true;\n}\n"
            ),
        }.items():
            with self.subTest(label):
                self.assertIsNone(pr.guard_floor(text))

    def test_review_false_negatives_are_guards(self):
        helper = "function x_php_supported() {\n\treturn PHP_VERSION_ID >= 80100;\n}\n"
        for label, text in {
            "helper after another operand": helper
            + "function plugin_x_check_config() {\n\treturn x_db_ok() && x_php_supported();\n}\n",
            "stored result returned": helper
            + "function plugin_x_check_config() {\n\t$ok = x_php_supported();\n\treturn $ok;\n}\n",
            "version_compare equal to -1": (
                "function plugin_x_check_config() {\n\tif (version_compare(PHP_VERSION, '8.1.0') === -1) {\n"
                "\t\treturn false;\n\t}\n}\n"
            ),
        }.items():
            with self.subTest(label):
                self.assertEqual(self.floor(text), (8, 1))

    def test_negated_and_major_guards_refuse(self):
        for text, version in (
            ("if (!version_compare(PHP_VERSION, '8.1', '>=')) {\n\tthrow new Exception('PHP 8.1');\n}", (8, 1)),
            ("if (version_compare(PHP_VERSION, '8.1', '>=') === false) {\n\tdie('PHP 8.1');\n}", (8, 1)),
            ("function plugin_x_install() {\n\tif (!(PHP_VERSION_ID >= 80100)) {\n\t\treturn false;\n\t}\n}", (8, 1)),
            (
                "function plugin_x_check_config() {\n\tif (version_compare(PHP_VERSION, '8.1.0') == -1) {\n\t\treturn false;\n\t}\n}",
                (8, 1),
            ),
            ("if (PHP_MAJOR_VERSION < 8) {\n\texit(1);\n}", (8, 0)),
        ):
            with self.subTest(text=text):
                guard = pr.guard_floor(text)
                self.assertEqual(guard[0] if guard else None, version)

    def test_feature_switch_below_is_not_a_guard(self):
        text = (
            "if (PHP_VERSION_ID < 80300) {\n\tfunction json_validate($s) { return true; }\n}\n"
            "function plugin_x_check_config() {\n\treturn PHP_VERSION_ID >= 80200;\n}\n"
        )
        self.assertEqual(pr.guard_floor(text), ((8, 2), 5))

    def test_changelog_fix_entries_are_not_floors(self):
        for text in (
            "* issue#12: Avoid undefined index warnings on PHP 8.4+\n",
            "* Remove dynamic property errors under PHP 8.2+\n",
            "* Correct return type warnings on PHP 8.0 or later\n",
        ):
            self.assertEqual(pr.floor_statements(text, markdown=False, explicit=True), [], text)
        self.assertEqual(
            [f[1] for f in pr.floor_statements("* dev: Require PHP 8.0 or later\n", markdown=False, explicit=True)],
            [(8, 0)],
        )

    def test_same_name_change_is_not_a_rename(self):
        self.assertFalse(pr.breaks_schema("db_execute('ALTER TABLE t CHANGE c c INT(11) NOT NULL');"))
        self.assertTrue(pr.breaks_schema("db_execute('ALTER TABLE t CHANGE old_name new_name int(11)');"))


class CompatLintTest(RepoCase):
    def test_compat_beyond_the_next_release_fails(self):
        found = errors(self.lint("compat/bad"), "info")
        self.assertEqual(len(found), 1)
        self.assertIn("1.2.33 is beyond the next Cacti release", found[0]["message"])
        self.assertEqual((found[0]["file"], found[0]["line"]), ("INFO", 12))

    def test_compat_naming_the_next_release_is_a_notice(self):
        found = [f for f in self.lint("compat/upcoming") if f["check"] == "info"]
        self.assertEqual([f["severity"] for f in found], [pr.NOTICE])
        self.assertIn("targets the next Cacti release", found[0]["message"])

    def test_released_compat_passes(self):
        self.assertEqual([f for f in self.lint("compat/good") if f["check"] == "info"], [])

    def test_next_line_release_passes_and_beyond_fails(self):
        self.assertIn((1, 3, 0), [pr.vkey(v)[:3] for v in pr.upcoming_releases((1, 2, 31))])
        self.assertNotIn((1, 4, 0), [pr.vkey(v)[:3] for v in pr.upcoming_releases((1, 2, 31))])

    def test_api_failure_falls_back_to_the_pinned_list_and_says_so(self):
        with mock.patch.object(pr, "api_get", side_effect=urllib.error.URLError("offline")):
            released, latest, note = pr.cacti_releases(None)
        self.assertEqual(latest, pr.parse_version(pr.PINNED_LATEST))
        self.assertIn((1, 2, 29), released)
        self.assertIn("pinned list", note or "")
        found = self.lint("compat/good", releases=(released, latest, note))
        self.assertTrue(any(f["severity"] == pr.WARNING and "pinned list" in f["message"] for f in found))

    def test_api_answer_is_used(self):
        answers = {
            "releases/latest": {"tag_name": "release/1.2.32"},
            "matching-refs": [
                {"ref": "refs/tags/release/1.2.31"},
                {"ref": "refs/tags/release/1.2.32"},
                {"ref": "refs/tags/release/1.2.0-beta1"},
            ],
        }
        with mock.patch.object(
            pr, "api_get", side_effect=lambda url, token: next(v for k, v in answers.items() if k in url)
        ):
            released, latest, note = pr.cacti_releases("token")
        self.assertEqual((latest, note), ((1, 2, 32), None))
        self.assertIn((1, 2, 32), released)


class PhpLintTest(RepoCase):
    def test_wmi_compat_older_than_its_php_floor(self):
        found = errors(self.lint("wmi/bad"), "php")
        self.assertEqual(len(found), 1)
        self.assertIn("compat 1.1.4 admits Cacti releases that do not run on PHP 8.2", found[0]["message"])
        self.assertIn("first Cacti release supporting PHP 8.2 is 1.2.23", found[0]["message"])
        self.assertEqual(errors(self.lint("wmi/good")), [])

    def test_npc_floor_unenforced_and_older_compat(self):
        found = self.lint("npc/bad")
        text = messages(errors(found, "php"))
        self.assertIn("README (README.md:7) sets a PHP 8.2 floor, but setup.php does not enforce it", text)
        self.assertIn("compat 1.2.1 admits Cacti releases that do not run on PHP 8.2", text)
        self.assertTrue(any(f["severity"] == pr.NOTICE and "add php = 8.2 to INFO" in f["message"] for f in found))
        self.assertEqual(errors(self.lint("npc/good")), [])

    def test_floor_in_each_source_needs_a_guard(self):
        for case, origin in (
            ("flowview", "INFO comment (INFO:13)"),
            ("reportit", "composer.json require.php (composer.json:6)"),
            ("maint", "CHANGELOG (CHANGELOG.md:6)"),
        ):
            with self.subTest(case=case):
                found = errors(self.lint(f"{case}/bad"), "php")
                self.assertEqual(len(found), 1, messages(found))
                self.assertIn(f"{origin} sets a PHP", found[0]["message"])
                self.assertEqual(found[0]["file"], "setup.php")
                self.assertEqual(errors(self.lint(f"{case}/good"), "php"), [])

    def test_test_suite_aside_is_not_a_second_floor(self):
        self.assertEqual(errors(self.lint("restapi/good")), [])

    def test_floors_that_disagree(self):
        self.commit("restapi/good")
        readme = self.tmp / "README.md"
        readme.write_text(readme.read_text() + "\nThe plugin requires PHP 8.2 or later.\n")
        run_git(self.tmp, "commit", "-qam", "disagree")
        found = errors(pr.lint(pr.GitTree(str(self.tmp), "HEAD"), "INFO", RELEASES), "php")
        self.assertIn("The stated PHP floors disagree", messages(found))
        self.assertIn("README states PHP 8.2, but INFO php is 8.1", messages(found))

    def test_changelog_floor_is_read_beside_a_readme_floor(self):
        self.commit("maint/bad")
        (self.tmp / "README.md").write_text("# Maint\n\nThe plugin requires PHP 8.1 or later.\n")
        run_git(self.tmp, "add", "README.md")
        run_git(self.tmp, "commit", "-qm", "readme")
        found = errors(pr.lint(pr.GitTree(str(self.tmp), "HEAD"), "INFO", RELEASES), "php")
        self.assertIn("8.0 in CHANGELOG (CHANGELOG.md:6)", messages(found))

    def test_guard_that_disagrees_with_the_floor(self):
        self.commit("npc/good")
        setup = self.tmp / "setup.php"
        setup.write_text(setup.read_text().replace("80200", "80100"))
        run_git(self.tmp, "commit", "-qam", "guard")
        found = errors(pr.lint(pr.GitTree(str(self.tmp), "HEAD"), "INFO", RELEASES), "php")
        self.assertIn("setup.php enforces PHP 8.1, but the stated floor is 8.2", messages(found))


class HistoryLintTest(RepoCase):
    def test_readme_claims_another_version(self):
        found = errors(self.lint("readme/bad"), "readme")
        self.assertEqual([f["line"] for f in found], [7, 11])
        self.assertIn("source branch row says version 1.8.3", found[0]["message"])
        self.assertIn('"the 3.0 development branch"', found[1]["message"])
        self.assertEqual(errors(self.lint("readme/good")), [])

    def test_version_bump_without_a_changelog_section(self):
        base = self.commit("flowview/good")
        info = self.tmp / "INFO"
        info.write_text(info.read_text().replace("version = 5.1.1", "version = 5.1.2"))
        run_git(self.tmp, "commit", "-qam", "bump")
        found = pr.lint(pr.GitTree(str(self.tmp), "HEAD"), "INFO", RELEASES, pr.GitTree(str(self.tmp), base))
        self.assertIn("CHANGELOG.md has no section for version 5.1.2", messages(errors(found, "changelog")))

    def test_history_checks_skip_without_a_version_change(self):
        base = self.commit("readme/bad")
        self.assertEqual(errors(self.lint("readme/bad", base=base), "readme"), [])

    def test_tag_must_match_info(self):
        self.assertIn(
            "Tag v1.2 does not match INFO version 1.3", messages(errors(self.lint("compat/good", tag="v1.2")))
        )
        self.assertEqual(errors(self.lint("compat/good", tag="v1.3.0"), "version"), [])


class SemverTest(RepoCase):
    def test_patch_release_with_features_and_a_new_table(self):
        self.commit("patch-features/base", tag="v5.0")
        self.commit("patch-features/bad")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertEqual((summary["bump"], summary["required"]), ("patch", "minor"))
        text = messages(errors(found))
        self.assertIn("CHANGELOG lists a feature: * feature#513", text)
        self.assertIn("CHANGELOG lists a feature: * feature#516", text)
        self.assertIn("adds table plugin_intropage_panel_render_cache", text)
        self.assertNotIn("removes or renames schema", text)
        feature = next(f for f in found if "feature#513" in f["message"])
        self.assertEqual((feature["file"], feature["line"]), ("CHANGELOG.md", 6))

    def test_minor_release_with_the_same_changes_passes(self):
        self.commit("patch-features/base", tag="v5.0")
        self.commit("patch-features/good")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertEqual(errors(found), [])
        self.assertEqual(summary["required"], "minor")

    def test_breaking_changes_under_a_minor(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertEqual(summary["required"], "major")
        text = messages(errors(found))
        for expected in (
            "removes realm 'Plugin -> Weathermap: Configure/Manage'",
            "removes setting weathermap_render_period",
            "deletes lib/poller-output.php, registered for the poller_output hook",
            "deletes cli/rebuild.php, a command line entry point",
            "removes template templates/Weathermap_Status.xml",
            "upgrade code removes or renames schema: db_execute('ALTER TABLE weathermap_maps DROP COLUMN",
        ):
            self.assertIn(expected, text)
        self.assertNotIn("DROP TABLE IF EXISTS weathermap_maps", text)
        drop = next(f for f in found if "DROP COLUMN" in f["message"])
        self.assertEqual((drop["file"], drop["line"]), ("setup.php", 37))
        # Every detection names a location; removals point at the previous tag.
        for f in errors(found):
            self.assertTrue(f["file"], f["message"])
        realm = next(f for f in found if "removes realm" in f["message"])
        self.assertEqual(realm["ref"], "base")
        self.assertIn("at v2.1", realm["message"])
        out = io.StringIO()
        with redirect_stdout(out):
            pr.annotate([realm], blocking=True)
        self.assertNotIn("file=", out.getvalue())

    def test_major_release_with_the_same_changes_passes(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/good")
        self.assertEqual(errors(pr.semver(str(self.tmp), "INFO")[0]), [])

    def test_commit_trailer_override(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad", trailer="Semver-Override: config changes only affect unsupported map files")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertEqual(errors(found), [])
        overridden = [f for f in found if f["severity"] == pr.WARNING]
        self.assertEqual(len(overridden), 1)
        self.assertIn("Semver gate overridden by commit", overridden[0]["message"])
        self.assertTrue(all(f["severity"] == pr.NOTICE for f in found if f not in overridden))
        self.assertIn("Semver-Override: config changes only affect unsupported map files", summary["override"][0])

    def test_label_override(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad")
        found, summary = pr.semver(str(self.tmp), "INFO", labels=["semver-override"])
        self.assertEqual(errors(found), [])
        self.assertEqual(summary["override"], ["pull request label 'semver-override'"])

    def test_blocking_pull_requests_accept_only_the_label(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad", trailer="Semver-Override: author says so")
        found, summary = pr.semver(str(self.tmp), "INFO", trusted_only=True)
        self.assertTrue(errors(found))
        self.assertIn("Semver-Override: author says so", summary["override_ignored"][0])
        found, _ = pr.semver(str(self.tmp), "INFO", labels=["semver-override"], trusted_only=True)
        self.assertEqual(errors(found), [])

    def test_maintenance_release_compares_with_its_branch(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/good", tag="v3.0")
        run_git(self.tmp, "checkout", "-q", "-b", "2.x", "v2.1")
        info = self.tmp / "INFO"
        info.write_text(info.read_text().replace("version = 2.1", "version = 2.1.1"))
        changelog = self.tmp / "CHANGELOG.md"
        changelog.write_text(
            changelog.read_text().replace("--- 2.1 ---", "--- 2.1.1 ---\n\n* issue: fix\n\n--- 2.1 ---")
        )
        run_git(self.tmp, "commit", "-qam", "2.1.1")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertEqual(errors(found), [], messages(found))
        self.assertEqual(summary["previous"], "v2.1")

    def test_version_tagged_on_another_branch_is_already_released(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/good", tag="v3.0")
        run_git(self.tmp, "checkout", "-q", "-b", "other", "v2.1")
        info = self.tmp / "INFO"
        info.write_text(info.read_text().replace("version = 2.1", "version = 3.0"))
        run_git(self.tmp, "commit", "-qam", "3.0 again")
        self.assertIn("already released as v3.0", messages(errors(pr.semver(str(self.tmp), "INFO")[0])))

    def set_version(self, version, message):
        info = self.tmp / "INFO"
        text = info.read_text()
        current = next(line for line in text.splitlines() if line.startswith("version = "))
        info.write_text(text.replace(current, f"version = {version}"))
        run_git(self.tmp, "commit", "-qam", message)

    def test_blocking_release_ignores_trailers_between_releases(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad", trailer="Semver-Override: contributor says so")
        run_git(self.tmp, "commit", "-q", "--allow-empty", "-m", "release 2.2")
        run_git(self.tmp, "tag", "v2.2")
        found, summary = pr.semver(str(self.tmp), "INFO", tag="v2.2", trusted_only=True)
        self.assertTrue(errors(found))
        self.assertIn("contributor says so", summary["override_ignored"][0])

    def test_blocking_release_accepts_only_an_annotated_tag(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad")
        run_git(self.tmp, "tag", "-a", "v2.2", "-m", "2.2\n\nSemver-Override: maintainer accepts")
        found, summary = pr.semver(str(self.tmp), "INFO", tag="v2.2", trusted_only=True)
        self.assertEqual(errors(found), [])
        self.assertEqual(summary["override"], ["annotated tag v2.2: Semver-Override: maintainer accepts"])
        warned = [f for f in found if f["severity"] == pr.WARNING]
        self.assertEqual(len(warned), 1)
        self.assertIn("Semver gate overridden by annotated tag v2.2", warned[0]["message"])

    def test_blocking_release_ignores_the_tagged_commit_and_lightweight_tags(self):
        self.commit("breaking/base", tag="v2.1")
        self.commit("breaking/bad", trailer="Semver-Override: author of the tagged commit")
        run_git(self.tmp, "tag", "v2.2")
        found, summary = pr.semver(str(self.tmp), "INFO", tag="v2.2", trusted_only=True)
        self.assertTrue(errors(found))
        self.assertNotIn("override", summary)
        self.assertIn("author of the tagged commit", summary["override_ignored"][0])

    def test_release_reads_the_merged_pull_request_labels(self):
        pulls = [
            {"merged_at": "2026-12-01T00:00:00Z", "labels": [{"name": "semver-override"}]},
            {"merged_at": None, "labels": [{"name": "semver-override-unmerged"}]},
        ]
        with mock.patch.object(pr, "api_get", return_value=pulls) as get:
            labels = pr.merged_pull_request_labels("a" * 40, "t", "Cacti/plugin_x")
        self.assertEqual(labels, ["semver-override"])
        self.assertTrue(get.call_args[0][0].endswith(f"/repos/Cacti/plugin_x/commits/{'a' * 40}/pulls"))
        self.assertEqual(pr.merged_pull_request_labels("a" * 40, "t", "bad repo"), [])

    def test_unreachable_newer_tag_is_still_the_baseline(self):
        self.commit("breaking/base", tag="v2.1")
        run_git(self.tmp, "checkout", "-q", "-b", "side")
        self.set_version("2.2", "2.2 on a side branch")
        run_git(self.tmp, "tag", "v2.2")
        run_git(self.tmp, "checkout", "-q", "main")
        self.set_version("2.3", "2.3")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertEqual(summary["previous"], "v2.2")
        self.assertIn("v2.2 is not an ancestor", messages(found))

    def test_lower_version_on_the_same_line_fails(self):
        self.commit("breaking/base", tag="v2.1")
        run_git(self.tmp, "checkout", "-q", "-b", "side")
        self.set_version("2.1.2", "2.1.2")
        run_git(self.tmp, "tag", "v2.1.2")
        run_git(self.tmp, "checkout", "-q", "main")
        self.set_version("2.1.1", "2.1.1")
        self.assertIn("lower than the released v2.1.2", messages(errors(pr.semver(str(self.tmp), "INFO")[0])))

    def test_downgrade_below_every_tag_fails(self):
        self.commit("breaking/base", tag="v2.1")
        self.set_version("1.0", "1.0")
        found, summary = pr.semver(str(self.tmp), "INFO")
        self.assertIn("lower than the released v2.1", messages(errors(found)))
        self.assertIsNone(summary["previous"])

    def test_version_below_every_tag_on_another_branch_fails(self):
        self.commit("breaking/base", tag="v2.1")
        run_git(self.tmp, "checkout", "-q", "--orphan", "unrelated")
        self.commit("breaking/base", message="an unrelated history")
        self.set_version("1.0", "1.0 on an unrelated history")
        self.assertIn("lower than every release tag", messages(errors(pr.semver(str(self.tmp), "INFO")[0])))

    def test_lower_unused_line_on_main_fails(self):
        self.commit("breaking/base", tag="v2.1")
        self.set_version("2.2", "2.2")
        run_git(self.tmp, "tag", "v2.2")
        self.set_version("1.5", "1.5 after 2.2 on main")
        found, _ = pr.semver(str(self.tmp), "INFO")
        self.assertIn("lower than the released v2.2", messages(errors(found)))

    def test_three_zero_zero_matches_tag_three_zero(self):
        self.commit("breaking/good", tag="v3.0")
        self.set_version("3.0.0", "3.0.0")
        self.assertIn("already released as v3.0", messages(errors(pr.semver(str(self.tmp), "INFO")[0])))

    def test_release_prepared_as_a_major_and_renumbered(self):
        self.commit("renumbered/base", tag="v2.1")
        self.commit("renumbered/prepared", message="release: prepare Weathermap 3.0 (#405)")
        self.commit("renumbered/bad", message="release: version the pending release as 2.2 instead of 3.0 (#406)")
        found = errors(pr.semver(str(self.tmp), "INFO", tag="v2.2")[0])
        self.assertEqual(len(found), 1)
        self.assertIn("INFO version was 3.0 at", found[0]["message"])
        self.assertIn("prepare Weathermap 3.0 (#405)", found[0]["message"])

    def test_release_kept_at_the_prepared_major_passes(self):
        self.commit("renumbered/base", tag="v2.1")
        self.commit("renumbered/prepared")
        self.commit("renumbered/good")
        self.assertEqual(errors(pr.semver(str(self.tmp), "INFO")[0]), [])

    def test_pull_request_without_a_version_change_skips(self):
        self.commit("patch-features/base", tag="v5.0")
        base = self.commit("patch-features/base", message="docs")
        found, summary = pr.semver(str(self.tmp), "INFO", base=base)
        self.assertEqual(found, [])
        self.assertIn("unchanged", summary["skipped"])

    def test_version_lower_than_a_release_and_gaps(self):
        self.commit("patch-features/base", tag="v4.0")
        self.commit("patch-features/base", tag="v5.0.4")
        self.commit("patch-features/bad")
        self.assertIn("lower than the released v5.0.4", messages(errors(pr.semver(str(self.tmp), "INFO")[0])))

    def test_version_gap_warns(self):
        self.commit("patch-features/base", tag="v1.1.4")
        self.commit("readme/good")
        found, _ = pr.semver(str(self.tmp), "INFO")
        self.assertIn(
            "Version 4.0 skips major version 2 to 3 after v1.1.4",
            messages([f for f in found if f["severity"] == pr.WARNING]),
        )


class MatrixTest(RepoCase):
    def matrix(self, fixture):
        self.commit(fixture)
        return pr.matrix(pr.GitTree(str(self.tmp), "HEAD"), "INFO", RELEASES, "8.2")[0]

    def test_oldest_compat_and_latest_on_the_floor(self):
        entries = self.matrix("flowview/good")
        self.assertEqual(
            [(e["cacti_ref"], e["php"], e["error"]) for e in entries],
            [("release/1.2.29", "8.1", ""), ("release/1.2.31", "8.1", "")],
        )

    def test_develop_runs_on_its_own_php_minimum(self):
        self.commit("compat/upcoming")
        info = self.tmp / "INFO"
        info.write_text(info.read_text().replace("compat = 1.2.32", "compat = 1.3.0"))
        run_git(self.tmp, "commit", "-qam", "1.3")
        entries = pr.matrix(pr.GitTree(str(self.tmp), "HEAD"), "INFO", RELEASES, "8.2")[0]
        self.assertEqual([(e["cacti_ref"], e["php"]) for e in entries], [("develop", "8.3")])

    def test_upcoming_compat_installs_from_its_branch(self):
        # Released Cacti refuses a compat that names the next release, so the
        # branch is the only entry.
        self.assertEqual([e["cacti_ref"] for e in self.matrix("compat/upcoming")], ["1.2.x"])

    def test_compat_before_the_cli_installer_cannot_run(self):
        entries = self.matrix("wmi/bad")
        self.assertIn("predates Cacti 1.2.0", entries[0]["error"])
        self.assertEqual(entries[1]["cacti_ref"], "release/1.2.31")

    def test_compat_beyond_the_next_release_cannot_run(self):
        self.assertIn("beyond the next Cacti release", self.matrix("compat/bad")[0]["error"])


class PublishTest(unittest.TestCase):
    report = {
        "findings": [
            pr.finding("semver", pr.ERROR, "CHANGELOG lists a feature: `x` | @someone", "CHANGELOG.md", 6),
            pr.finding("php", pr.NOTICE, "add php = 8.2 to INFO", "INFO"),
        ],
        "semver": {"new": "5.0.1", "previous": "v5.0", "bump": "patch", "required": "minor"},
    }

    def run_publish(self, mode, env=None):
        summary = Path(tempfile.mkstemp()[1])
        self.addCleanup(summary.unlink)
        out = io.StringIO()
        with redirect_stdout(out):
            status = pr.publish({**self.report, "mode": mode}, {"GITHUB_STEP_SUMMARY": str(summary), **(env or {})})
        return status, out.getvalue(), summary.read_text()

    def test_advisory_reports_without_failing(self):
        status, out, summary = self.run_publish("advisory")
        self.assertEqual(status, 0)
        self.assertIn("::warning file=CHANGELOG.md,line=6::", out)
        self.assertIn("a patch bump; the changes need at least minor", summary)
        self.assertIn("`` CHANGELOG lists a feature: `x` \\| @someone ``", summary)

    def test_annotation_escapes_the_file_property(self):
        out = io.StringIO()
        with redirect_stdout(out):
            pr.annotate([pr.finding("php", pr.ERROR, "x", "a,b::c%.php", 3)], blocking=True)
        self.assertEqual(out.getvalue().strip(), "::error file=a%2Cb%3A%3Ac%25.php,line=3::x")

    def test_repository_text_cannot_inject_markup(self):
        hostile = (
            "* feature: ![x](http://example.invalid/i.png) <img src=x onerror=alert(1)> "
            "[link](http://example.invalid) http://example.invalid ``` @someone"
        )
        body = pr.render({"findings": [pr.finding("semver", pr.ERROR, hostile, "CHANGELOG.md", 3)]})
        row = next(line for line in body.splitlines() if line.startswith("| error |"))
        cell = row.split(" | ")[-1].removesuffix(" |")
        # One code span whose fence is longer than the ``` run inside it.
        self.assertTrue(cell.startswith("```` ") and cell.endswith(" ````"), cell)
        self.assertEqual(cell.count("````"), 2)
        self.assertNotIn("|", cell.replace("\\|", ""))

    def test_blocking_fails_on_an_error(self):
        status, out, _ = self.run_publish("blocking")
        self.assertEqual(status, 1)
        self.assertIn("::error file=CHANGELOG.md,line=6::", out)

    def test_read_only_token_still_reports(self):
        with mock.patch.object(
            pr, "api_send", side_effect=urllib.error.HTTPError("u", 403, "Forbidden", email.message.Message(), None)
        ):
            status, out, _ = self.run_publish(
                "advisory", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "Cacti/plugin_x", "PR_NUMBER": "7"}
            )
        self.assertEqual(status, 0)
        self.assertIn("Could not comment", out)

    def test_release_with_findings_opens_an_issue(self):
        calls = []

        def fake(method, url, token, body=None):
            calls.append((method, url, body))
            return []

        with mock.patch.object(pr, "api_send", side_effect=fake):
            self.run_publish(
                "advisory", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "Cacti/plugin_x", "RELEASE_TAG": "v5.0.1"}
            )
        self.assertEqual(calls[-1][0], "POST")
        self.assertTrue(calls[-1][1].endswith("/repos/Cacti/plugin_x/issues"))
        self.assertEqual(calls[-1][2]["title"], "Release checks for v5.0.1")

    def test_main_reads_the_encoded_report(self):
        encoded = base64.b64encode(json.dumps(self.report).encode()).decode()
        with mock.patch.dict(os.environ, {"REPORT_B64": encoded}, clear=True), redirect_stdout(io.StringIO()):
            self.assertEqual(pr.main(["publish", "--mode", "blocking"]), 1)


class CommandLineTest(RepoCase):
    def test_rejects_option_like_revisions_and_outside_paths(self):
        self.commit("compat/good")
        repo = str(self.tmp)
        for args in (
            ["lint", "--plugin", repo, "--ref", "--output=/tmp/x"],
            ["semver", "--plugin", repo, "--base", "HEAD..HEAD"],
            ["lint", "--plugin", repo, "--tag", "-v1"],
            ["lint", "--plugin", repo, "--info", "../INFO"],
            ["lint", "--plugin", repo, "--info", "/etc/passwd"],
            ["lint", "--plugin", repo, "--out", "/tmp/plugin-release.json"],
            ["lint", "--plugin", str(self.tmp / "missing")],
            ["publish", "--report", "/etc/passwd"],
        ):
            with self.subTest(args=args), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
                pr.main(args)
            self.assertEqual(raised.exception.code, 2)

    def test_writes_the_report_inside_the_working_directory(self):
        self.commit("compat/good")
        cwd = os.getcwd()
        self.addCleanup(os.chdir, cwd)
        os.chdir(self.tmp)
        with mock.patch.object(pr, "cacti_releases", return_value=RELEASES):
            self.assertEqual(pr.main(["lint", "--plugin", ".", "--ref", "HEAD", "--out", "lint.json"]), 0)
        self.assertIn("findings", json.loads((self.tmp / "lint.json").read_text()))


if __name__ == "__main__":
    unittest.main()
