# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Compose the security review prompt for a repository.

Writes the base prompt, followed by prompts/security-review-plugin.md when
the caller says the repository is a Cacti plugin (`--plugin true`) or, with
`--plugin auto`, when its setup.php defines a plugin_<name>_install()
function. The base prompt is copied unchanged so it can stay identical to
the Cacti core prompt it comes from.
"""

import argparse
import os
import re
import sys
import tempfile
from pathlib import Path

PLUGIN_SECTION = Path(__file__).resolve().parent.parent / "prompts" / "security-review-plugin.md"

# setup.php comes from the pull request; only this much of it is read.
MAX_SETUP_BYTES = 1_000_000

_INSTALL_FUNCTION = re.compile(r"^[ \t]*function[ \t]+&?[ \t]*plugin_[A-Za-z0-9_]+_install[ \t]*\(", re.M | re.I)


def confined(path_text):
    """Resolve a path argument and require it inside the working directory,
    RUNNER_TEMP or the temporary directory, where a workflow keeps its files."""
    resolved = os.path.realpath(path_text)
    roots = [os.getcwd(), tempfile.gettempdir()]
    if os.environ.get("RUNNER_TEMP"):
        roots.append(os.environ["RUNNER_TEMP"])
    for root in roots:
        root = os.path.realpath(root)
        if os.path.commonpath([root, resolved]) == root:
            return Path(resolved)
    raise SystemExit(f"{path_text} is outside the working directory and the temporary directory")


def is_plugin(repo):
    """Return True when repo/setup.php defines plugin_<name>_install()."""
    setup = Path(repo) / "setup.php"
    if not setup.is_file() or setup.is_symlink():
        return False
    with setup.open("rb") as fh:
        text = fh.read(MAX_SETUP_BYTES).decode("utf-8", errors="replace")
    return bool(_INSTALL_FUNCTION.search(text))


def compose(base_text, plugin_mode, repo):
    """Return (prompt text, whether the plugin section was added)."""
    if plugin_mode == "true":
        include = True
    elif plugin_mode == "false":
        include = False
    else:
        include = is_plugin(repo)
    if not include:
        return base_text, False
    section = PLUGIN_SECTION.read_text(encoding="utf-8")
    return base_text.rstrip("\n") + "\n\n" + section, True


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compose the security review prompt for a repository.")
    parser.add_argument("--base", required=True, help="base security review prompt")
    parser.add_argument("--plugin", choices=("true", "false", "auto"), default="auto")
    parser.add_argument("--repo", default=".", help="checkout to inspect for --plugin auto")
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)

    base = confined(args.base)
    repo = confined(args.repo)
    output = confined(args.output)
    text, added = compose(base.read_text(encoding="utf-8"), args.plugin, repo)
    output.write_text(text, encoding="utf-8")
    print("plugin section " + ("included" if added else "not included"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
