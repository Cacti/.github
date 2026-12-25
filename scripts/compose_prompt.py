# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Compose the security review prompt for a repository.

Prints prompts/security-review.md, followed by
prompts/security-review-plugin.md when the caller says the repository is a
Cacti plugin (`--plugin true`) or, with `--plugin auto`, when setup.php in
the working directory defines a plugin_<name>_install() function. The base
prompt is copied unchanged so it can stay identical to the Cacti core prompt
it comes from. The script takes no path arguments: it reads the prompts from
this repository and inspects the working directory.
"""

import argparse
import re
import sys
from pathlib import Path

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
BASE_PROMPT = PROMPTS / "security-review.md"
PLUGIN_SECTION = PROMPTS / "security-review-plugin.md"

# setup.php comes from the pull request; only this much of it is read.
MAX_SETUP_BYTES = 1_000_000

_INSTALL_FUNCTION = re.compile(r"^[ \t]*function[ \t]+(?:&[ \t]*)?plugin_[A-Za-z0-9_]+_install[ \t]*\(", re.M | re.I)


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
    parser = argparse.ArgumentParser(description="Print the security review prompt for the working directory.")
    parser.add_argument("--plugin", choices=("true", "false", "auto"), default="auto")
    args = parser.parse_args(argv)

    text, added = compose(BASE_PROMPT.read_text(encoding="utf-8"), args.plugin, Path("."))
    sys.stdout.write(text)
    print("plugin section " + ("included" if added else "not included"), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
