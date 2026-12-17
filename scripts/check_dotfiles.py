# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Check a repository's .gitignore and .gitattributes against what it ships.

Two checks, both read-only:

1. Tracked but ignored. Lists the tracked files that the repository's own
   ignore rules, its .gitignore files and .git/info/exclude, match
   (`git ls-files -ci --exclude-standard`). A user's global excludes file is
   not read, so the result is the same on every machine.
   Such a rule either is wrong or needs a `!` negation; a file that is meant
   to be tracked under an ignored path goes on the allow list.

2. Development directories in the release archive. A top-level tests/ or
   .github/ directory must not ship in `git archive`, which builds release
   tarballs, so it needs `export-ignore` in .gitattributes. The check reads
   the archive itself, so every way of writing the attribute counts.

Usage: check_dotfiles.py [--allow ENTRY]... [--allow-file FILE] [--rev REV] [REPO]

An allow entry is a path, a directory ending in "/", or a glob in which "*"
also matches "/". An allow file holds one entry per line; blank lines and
text after "#" are ignored.

Exits 0 when both checks pass, 1 when either finds a problem and 2 when git
fails or the arguments are wrong.
"""

import argparse
import fnmatch
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

# Top-level directories that only serve development and CI.
EXPORT_IGNORED_DIRS = ("tests", ".github")


class GitError(Exception):
    pass


def git(repo: Path, *args: str, stdin: bytes | None = None, ok: tuple[int, ...] = (0,)) -> bytes:
    # Only the repository's own rules count, not the caller's global ignore
    # or attributes file.
    command = ["git", "-C", str(repo), "-c", f"core.excludesFile={os.devnull}"]
    command += ["-c", f"core.attributesFile={os.devnull}", *args]
    result = subprocess.run(command, input=stdin, capture_output=True)
    if result.returncode not in ok:
        raise GitError(f"git {args[0]}: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def split_z(output: bytes) -> list[str]:
    return [item.decode("utf-8", errors="surrogateescape") for item in output.split(b"\0") if item]


def shown(path: str) -> str:
    """Make a path that is not valid UTF-8 printable."""
    return path.encode("utf-8", errors="surrogateescape").decode("utf-8", errors="backslashreplace")


def parse_allow(text: str) -> list[str]:
    entries = []
    for line in text.splitlines():
        entry = line.split("#", 1)[0].strip()
        if entry:
            entries.append(entry)
    return entries


def allowed_by(path: str, entry: str) -> bool:
    if entry.endswith("/"):
        return path.startswith(entry)
    return path == entry or fnmatch.fnmatchcase(path, entry)


def tracked_ignored(repo: Path) -> list[tuple[str, str]]:
    """Return (path, rule) for every tracked file an ignore rule matches."""
    paths = split_z(git(repo, "ls-files", "-z", "--cached", "--ignored", "--exclude-standard"))
    if not paths:
        return []
    # check-ignore -v -z prints source, line, pattern and path per match.
    # --no-index judges the rules alone, since the index would excuse every
    # tracked file. Exit 1 means no match.
    stdin = b"".join(path.encode("utf-8", errors="surrogateescape") + b"\0" for path in paths)
    output = git(repo, "check-ignore", "-v", "-z", "--no-index", "--stdin", stdin=stdin, ok=(0, 1))
    fields = output.split(b"\0")
    rules = {}
    for i in range(0, len(fields) - 3, 4):
        source, line, pattern, path = (f.decode("utf-8", errors="surrogateescape") for f in fields[i : i + 4])
        rules[path] = f"{source}:{line}:{pattern}"
    return [(path, rules.get(path, "?")) for path in paths]


def shipped_dirs(repo: Path, rev: str) -> list[str]:
    """Return the development directories that `git archive rev` includes."""
    present = set(split_z(git(repo, "ls-tree", "-z", "-d", "--name-only", rev, "--")))
    wanted = [name for name in EXPORT_IGNORED_DIRS if name in present]
    if not wanted:
        return []
    found: set[str] = set()
    # A plugin's archive is small enough to read into memory.
    data = git(repo, "archive", "--format=tar", rev, "--")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        # git archive leaves out empty trees, so any entry means files ship.
        for member in archive:
            top = member.name.split("/", 1)[0]
            if top in wanted:
                found.add(top)
    return [name for name in wanted if name in found]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check .gitignore and .gitattributes against the tracked files.")
    parser.add_argument("repo", nargs="?", default=".", help="repository to check (default: the current directory)")
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="ENTRY",
        help="tracked file that may match an ignore rule: a path, a directory ending in /, or a glob",
    )
    parser.add_argument("--allow-file", metavar="FILE", help="file with one allow entry per line; # starts a comment")
    parser.add_argument(
        "--rev",
        default="HEAD",
        help="commit whose archive is checked (default: HEAD); the ignore check always reads the index",
    )
    args = parser.parse_args(argv)

    allow = [entry for value in args.allow for entry in parse_allow(value)]
    if args.allow_file:
        try:
            allow += parse_allow(Path(args.allow_file).read_text(encoding="utf-8"))
        except OSError as exc:
            print(f"cannot read the allow file: {exc}", file=sys.stderr)
            return 2

    if args.rev.startswith("-"):
        print("--rev must name a commit", file=sys.stderr)
        return 2

    repo = Path(args.repo)
    try:
        ignored = tracked_ignored(repo)
        shipped = shipped_dirs(repo, args.rev)
    except GitError as exc:
        print(exc, file=sys.stderr)
        return 2

    problems = 0
    used = set()
    for path, rule in ignored:
        matches = [entry for entry in allow if allowed_by(path, entry)]
        if matches:
            used.update(matches)
            continue
        problems += 1
        print(
            f"tracked but ignored: {shown(path)} (matched by {shown(rule)}); fix the rule, add a ! negation or allow the file"
        )
    for name in shipped:
        problems += 1
        print(f"not export-ignored: {name}/ ships in git archive; add '/{name}/ export-ignore' to .gitattributes")
    for entry in allow:
        if entry not in used:
            print(f"note: allow entry matches no tracked and ignored file: {entry}", file=sys.stderr)

    if problems:
        print(f"{problems} dotfile problem(s) found")
        return 1
    print("dotfile checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
