# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Tests for scripts/compose_prompt.py and prompts/security-review-plugin.md."""

import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
# The scripts are the "scripts" package at the repository root, as the
# workflows run them; this keeps the tests independent of the working directory.
sys.path.insert(0, str(REPO))

from scripts import compose_prompt  # noqa: E402

SECTION = (REPO / "prompts" / "security-review-plugin.md").read_text(encoding="utf-8")
BASE = "You review pull requests.\n\nDecision first.\n"

# Core functions the section names; checked against a Cacti clone when
# CACTI_CORE_DIR is set, at CACTI_CORE_REF (default HEAD).
CORE_HELPERS = (
    "api_plugin_register_hook",
    "api_plugin_register_realm",
    "api_user_realm_auth",
    "is_realm_allowed",
    "db_execute_prepared",
    "db_qstr",
    "cacti_escapeshellarg",
)


class ComposeTest(unittest.TestCase):
    def repo_with(self, setup_text=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if setup_text is not None:
            Path(tmp.name, "setup.php").write_text(setup_text, encoding="utf-8")
        return tmp.name

    def test_auto_detects_a_plugin(self):
        repo = self.repo_with("<?php\nfunction plugin_thold_install() {\n}\n")
        text, added = compose_prompt.compose(BASE, "auto", repo)
        self.assertTrue(added)
        self.assertTrue(text.startswith(BASE.rstrip("\n")))
        self.assertTrue(text.endswith(SECTION))

    def test_auto_skips_other_repositories(self):
        for setup in (
            None,
            "<?php\nfunction plugin_thold_uninstall() {}\n",
            "<?php\n// function plugin_x_install() is documented elsewhere\n",
            "<?php\n$f = 'plugin_x_install';\n",
        ):
            with self.subTest(setup=setup):
                self.assertEqual(compose_prompt.compose(BASE, "auto", self.repo_with(setup)), (BASE, False))

    def test_explicit_modes_override_detection(self):
        plugin = self.repo_with("<?php\nfunction plugin_x_install() {}\n")
        self.assertEqual(compose_prompt.compose(BASE, "false", plugin), (BASE, False))
        self.assertTrue(compose_prompt.compose(BASE, "true", self.repo_with())[1])

    def test_symlinked_setup_is_not_followed(self):
        repo = self.repo_with()
        target = Path(repo, "elsewhere.php")
        target.write_text("<?php\nfunction plugin_x_install() {}\n", encoding="utf-8")
        Path(repo, "setup.php").symlink_to(target)
        self.assertFalse(compose_prompt.is_plugin(repo))

    def test_cli_prints_the_prompt_for_the_working_directory(self):
        repo = self.repo_with("<?php\nfunction plugin_x_install() {}\n")
        prompts = Path(repo, "prompts")
        prompts.mkdir()
        Path(prompts, "security-review.md").write_text(BASE, encoding="utf-8")
        with (
            mock.patch.object(compose_prompt, "BASE_PROMPT", prompts / "security-review.md"),
            redirect_stdout(io.StringIO()) as out,
            redirect_stderr(io.StringIO()) as err,
        ):
            cwd = os.getcwd()
            os.chdir(repo)
            try:
                self.assertEqual(compose_prompt.main([]), 0)
            finally:
                os.chdir(cwd)
        self.assertTrue(out.getvalue().startswith(BASE.rstrip("\n")))
        self.assertIn("## Cacti plugin review", out.getvalue())
        self.assertIn("plugin section included", err.getvalue())

    def test_cli_takes_no_path_arguments(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            compose_prompt.main(["--base", "/etc/hosts"])


class SectionTest(unittest.TestCase):
    def test_covers_each_family(self):
        for phrase in (
            "api_plugin_register_hook()",
            "api_plugin_register_realm()",
            "plugin_<name>_upgrade()",
            "poller_bottom",
            "include('./include/auth.php')",
            "CSRF",
        ):
            self.assertIn(phrase, SECTION)
        self.assertEqual(len(re.findall(r"^\d+\. \*\*", SECTION, re.M)), 5)

    def test_names_families_without_exploit_detail(self):
        self.assertIn("Never include exploit steps", SECTION)
        self.assertNotIn("```", SECTION)
        for pattern in (
            r"(?i)\bor\s+1\s*=\s*1",
            r"(?i)<script",
            r"(?i)union\s+select",
            r"\$\(",
            r"(?i)\bcurl\b",
            r"(?i)\bpoc\b",
            r";\s*(id|whoami|cat)\b",
            r"(?i)ghsa-",
        ):
            self.assertIsNone(re.search(pattern, SECTION), pattern)

    @unittest.skipUnless(os.environ.get("CACTI_CORE_DIR"), "set CACTI_CORE_DIR to a Cacti clone to check helper names")
    def test_helpers_exist_in_core(self):
        core = os.environ["CACTI_CORE_DIR"]
        # A revision, so a clone without a checked-out tree works too.
        revision = os.environ.get("CACTI_CORE_REF", "HEAD")
        for name in CORE_HELPERS:
            self.assertIn(name + "(", SECTION)
            found = subprocess.run(
                ["git", "-C", core, "grep", "-q", "-E", rf"function {name}\s*\(", revision, "--", "lib", "include"],
                check=False,
            )
            self.assertEqual(found.returncode, 0, f"{name} at {revision}")


if __name__ == "__main__":
    unittest.main()
