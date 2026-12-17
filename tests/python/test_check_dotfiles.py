# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Tests for scripts/check_dotfiles.py, against real repositories in a temporary directory."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

# The scripts are the "scripts" package at the repository root, as the
# workflows run them; this keeps the tests independent of the working directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import check_dotfiles  # noqa: E402

CLEAN_ATTRIBUTES = "* text=auto eol=lf\n/.github/ export-ignore\n/tests/ export-ignore\n"


class CheckDotfilesTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.repo = base / "plugin"
        self.repo.mkdir()
        # The caller's git configuration must not leak in, except where a test
        # sets a global excludes file on purpose.
        self.global_config = base / "gitconfig"
        self.global_config.write_text("", encoding="utf-8")
        env = mock.patch.dict(
            os.environ,
            {"GIT_CONFIG_GLOBAL": str(self.global_config), "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(base)},
        )
        env.start()
        self.addCleanup(env.stop)
        self.git("init", "-q", "-b", "main")

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.test", "-c", "commit.gpgsign=false", *args],
            cwd=self.repo,
            check=True,
            capture_output=True,
        )

    def write(self, name, text="x\n"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, files, force=()):
        """Write and commit files; the names in force are added with -f past the ignore rules."""
        for name, text in files.items():
            self.write(name, text)
        self.git("add", "--", *[name for name in files if name not in force])
        if force:
            self.git("add", "-f", "--", *force)
        self.git("commit", "-q", "-m", "test")

    def run_main(self, *args):
        with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            status = check_dotfiles.main([*args, str(self.repo)])
        return status, out.getvalue(), err.getvalue()

    def test_clean_repository_passes(self):
        self.commit(
            {
                ".gitattributes": CLEAN_ATTRIBUTES,
                ".gitignore": "/vendor/\n",
                "setup.php": "<?php\n",
                "tests/a.php": "<?php\n",
                ".github/workflows/ci.yml": "on: push\n",
            }
        )
        status, out, err = self.run_main()
        self.assertEqual(status, 0, out + err)
        self.assertIn("dotfile checks passed", out)

    def test_reports_a_tracked_file_that_a_rule_ignores(self):
        self.commit(
            {".gitattributes": CLEAN_ATTRIBUTES, ".gitignore": "# local\nlocales/*.mo\n", "locales/de.mo": "m"},
            force=("locales/de.mo",),
        )
        status, out, _ = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("tracked but ignored: locales/de.mo (matched by .gitignore:2:locales/*.mo)", out)
        self.assertIn("1 dotfile problem(s) found", out)

    def test_names_the_rule_of_a_nested_gitignore(self):
        self.commit(
            {".gitattributes": CLEAN_ATTRIBUTES, "lib/.gitignore": "*.cache\n", "lib/data.cache": "c"},
            force=("lib/data.cache",),
        )
        _, out, _ = self.run_main()
        self.assertIn("lib/data.cache (matched by lib/.gitignore:1:*.cache)", out)

    def test_handles_names_with_spaces_and_non_ascii(self):
        self.commit(
            {".gitattributes": CLEAN_ATTRIBUTES, ".gitignore": "*.log\n", "dir with space/é.log": "l"},
            force=("dir with space/é.log",),
        )
        status, out, _ = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("tracked but ignored: dir with space/é.log (matched by .gitignore:1:*.log)", out)

    def test_negation_clears_a_placeholder(self):
        self.commit(
            {
                ".gitattributes": CLEAN_ATTRIBUTES,
                ".gitignore": "cache/*\n!cache/index.php\n",
                "cache/index.php": "<?php\n",
            }
        )
        self.assertEqual(self.run_main()[0], 0)

    def test_allow_entries_by_path_directory_and_glob(self):
        self.commit(
            {
                ".gitattributes": CLEAN_ATTRIBUTES,
                ".gitignore": "vendor/\n*.mo\nscripts/**\n",
                "vendor/lib/a.php": "<?php\n",
                "locales/de.mo": "m",
                "scripts/x/y.php": "<?php\n",
            },
            force=("vendor/lib/a.php", "locales/de.mo", "scripts/x/y.php"),
        )
        status, out, err = self.run_main("--allow", "vendor/", "--allow", "locales/de.mo", "--allow", "scripts/*.php")
        self.assertEqual(status, 0, out + err)
        # Only the matching entries clear a file.
        status, out, _ = self.run_main("--allow", "vendor", "--allow", "locales/*.po")
        self.assertEqual(status, 1)
        self.assertEqual(out.count("tracked but ignored:"), 3)

    def test_allow_file_skips_comments_blank_lines_and_carriage_returns(self):
        self.commit(
            {".gitattributes": CLEAN_ATTRIBUTES, ".gitignore": "*.mo\n", "a.mo": "m", "b.mo": "m"},
            force=("a.mo", "b.mo"),
        )
        allow = Path(self.tmp.name) / "allow.txt"
        allow.write_bytes(b"# tracked catalogs\r\n\r\na.mo   # first\r\n  b.mo\r\n")
        status, out, err = self.run_main("--allow-file", str(allow))
        self.assertEqual(status, 0, out + err)

    def test_multiline_allow_value_is_split_like_the_file(self):
        # The workflow passes its newline-separated input this way.
        self.commit(
            {".gitattributes": CLEAN_ATTRIBUTES, ".gitignore": "*.mo\n", "a.mo": "m", "b.mo": "m"},
            force=("a.mo", "b.mo"),
        )
        self.assertEqual(self.run_main("--allow", "a.mo\nb.mo\n")[0], 0)

    def test_notes_an_allow_entry_that_matches_nothing(self):
        self.commit({".gitattributes": CLEAN_ATTRIBUTES, "setup.php": "<?php\n"})
        status, _, err = self.run_main("--allow", "gone.php")
        self.assertEqual(status, 0)
        self.assertIn("allow entry matches no tracked and ignored file: gone.php", err)

    def test_ignores_the_callers_global_excludes_file(self):
        excludes = Path(self.tmp.name) / "global-ignore"
        excludes.write_text("vendor/\n", encoding="utf-8")
        self.global_config.write_text(f"[core]\n\texcludesFile = {excludes}\n", encoding="utf-8")
        self.commit({".gitattributes": CLEAN_ATTRIBUTES, "vendor/lib/a.php": "<?php\n"}, force=("vendor/lib/a.php",))
        status, out, err = self.run_main()
        self.assertEqual(status, 0, out + err)

    def test_ignores_the_callers_global_attributes_file(self):
        attributes = Path(self.tmp.name) / "global-attributes"
        attributes.write_text("tests export-ignore\n", encoding="utf-8")
        self.global_config.write_text(f"[core]\n\tattributesFile = {attributes}\n", encoding="utf-8")
        self.commit({".gitattributes": "* text=auto\n", "tests/a.php": "<?php\n"})
        self.assertEqual(self.run_main()[0], 1)

    def test_prints_a_name_that_is_not_utf8(self):
        self.commit({".gitattributes": CLEAN_ATTRIBUTES, ".gitignore": "*.log\n"})
        name = b"bad\xff.log"
        (self.repo / os.fsdecode(name)).write_bytes(b"l")
        self.git("add", "-f", "--", os.fsdecode(name))
        self.git("commit", "-q", "-m", "binary name")
        status, out, _ = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("tracked but ignored: bad\\xff.log", out)

    def test_reports_tests_and_github_without_export_ignore(self):
        self.commit(
            {
                ".gitattributes": "* text=auto eol=lf\n",
                "tests/a.php": "<?php\n",
                ".github/workflows/ci.yml": "on: push\n",
            }
        )
        status, out, _ = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("not export-ignored: tests/ ships in git archive; add '/tests/ export-ignore'", out)
        self.assertIn("not export-ignored: .github/ ships in git archive; add '/.github/ export-ignore'", out)
        self.assertIn("2 dotfile problem(s) found", out)

    def test_reports_a_partial_export_ignore(self):
        self.commit(
            {
                ".gitattributes": "/tests/unit/ export-ignore\n/.github/ export-ignore\n",
                "tests/unit/a.php": "<?php\n",
                "tests/e2e/b.php": "<?php\n",
            }
        )
        status, out, _ = self.run_main()
        self.assertEqual(status, 1)
        self.assertIn("not export-ignored: tests/", out)
        self.assertNotIn(".github/", out)

    def test_accepts_every_spelling_of_export_ignore(self):
        for attributes in ("/tests/ export-ignore\n", "tests export-ignore\n", "/tests/** export-ignore\n"):
            with self.subTest(attributes=attributes):
                self.commit({".gitattributes": attributes, "tests/sub/a.php": "<?php\n"})
                status, out, err = self.run_main()
                self.assertEqual(status, 0, attributes + out + err)

    def test_nested_tests_directory_is_not_checked(self):
        self.commit({".gitattributes": "* text=auto\n", "lib/tests/a.php": "<?php\n"})
        self.assertEqual(self.run_main()[0], 0)

    def test_a_tests_file_at_the_top_is_not_a_directory(self):
        self.commit({".gitattributes": "* text=auto\n", "tests": "not a directory\n"})
        self.assertEqual(self.run_main()[0], 0)

    def test_reads_the_attributes_of_the_checked_commit(self):
        self.commit({".gitattributes": "* text=auto\n", "tests/a.php": "<?php\n"})
        # An uncommitted fix does not count: the release archive is built from the commit.
        self.write(".gitattributes", "/tests/ export-ignore\n")
        self.assertEqual(self.run_main()[0], 1)

    def test_rev_selects_the_commit(self):
        self.commit({".gitattributes": "* text=auto\n", "tests/a.php": "<?php\n"})
        self.commit({".gitattributes": "/tests/ export-ignore\n"})
        self.assertEqual(self.run_main()[0], 0)
        self.assertEqual(self.run_main("--rev", "HEAD~1")[0], 1)

    def test_git_errors_exit_2(self):
        not_a_repo = Path(self.tmp.name) / "empty"
        not_a_repo.mkdir()
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as err:
            status = check_dotfiles.main([str(not_a_repo)])
        self.assertEqual(status, 2)
        self.assertIn("git ls-files", err.getvalue())

    def test_unknown_rev_and_option_like_rev_exit_2(self):
        self.commit({"setup.php": "<?php\n"})
        self.assertEqual(self.run_main("--rev", "nope")[0], 2)
        self.assertEqual(self.run_main("--rev=--output=/tmp/x")[0], 2)

    def test_missing_allow_file_exits_2(self):
        self.commit({"setup.php": "<?php\n"})
        status, _, err = self.run_main("--allow-file", str(Path(self.tmp.name) / "missing.txt"))
        self.assertEqual(status, 2)
        self.assertIn("cannot read the allow file", err)


if __name__ == "__main__":
    unittest.main()
