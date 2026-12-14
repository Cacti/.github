# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Release checks for Cacti plugins.

lint     Check INFO (compat, version, php), every stated PHP floor against
         INFO and the runtime guard in setup.php, the PHP floor against the
         declared compat, and, for a version change or a release, the
         CHANGELOG section and the README's version claims.
semver   Compare the new version with the previous release tag and explain,
         with file:line, each change that needs a larger bump.
matrix   Print the install smoke test matrix: the oldest declared compat
         release and the latest Cacti release, on the declared PHP floor.
publish  Write the job summary and annotations, comment on the pull request
         or open an issue for a published release, and exit 1 only in
         blocking mode when an error stands.

The plugin is read through git at one commit, never executed.
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import PurePosixPath

ERROR, WARNING, NOTICE = "error", "warning", "notice"
PATCH, MINOR, MAJOR = 0, 1, 2
BUMP_NAMES = {PATCH: "patch", MINOR: "minor", MAJOR: "major"}

COMMENT_MARKER = "<!-- cacti-plugin-release-checks -->"
API = "https://api.github.com"

# Released Cacti versions, used when the GitHub API cannot be read; the run
# says so. Refresh with each Cacti release:
#   git ls-remote --tags https://github.com/Cacti/cacti 'refs/tags/release/*'
PINNED_LATEST = "1.2.31"
PINNED_RELEASES = frozenset(
    [f"1.0.{n}" for n in range(7)] + [f"1.1.{n}" for n in range(39)] + [f"1.2.{n}" for n in range(32)]
)

# The first Cacti release that runs on each PHP version. Cacti 1.2.x has no
# composer.json, and its CACTI_PHP_VERSION_MINIMUM (include/global_constants.php)
# stays 5.4.0 at every tag, so the bound that matters for a plugin is the
# newest PHP its compat release supports. Sources, in Cacti/cacti:
#   7.4  CHANGELOG 1.2.8 issue#3120 (PHP 7.4 incompatibilities)
#   8.0  CHANGELOG 1.2.17 issue#4001 (Ensure Cacti can support PHP 8)
#   8.1  CHANGELOG 1.2.22 issue#4853 (PHP 8.1 deprecation warnings); syntax.yml
#        lints 8.1 from release/1.2.21, the release that adds the file
#   8.2  .github/workflows/syntax.yml adds 8.2 at release/1.2.23; issue#5068
#   8.3  CHANGELOG 1.2.27 issue#5622
#   8.4  CHANGELOG 1.2.29 issue#5986
#   8.5  CHANGELOG 1.2.31 issue#6945
# A floor above the last entry maps to the last entry.
PHP_FIRST_CACTI = {
    (7, 4): (1, 2, 8),
    (8, 0): (1, 2, 17),
    (8, 1): (1, 2, 22),
    (8, 2): (1, 2, 23),
    (8, 3): (1, 2, 27),
    (8, 4): (1, 2, 29),
    (8, 5): (1, 2, 31),
}

# The PHP that Cacti 1.3 (the develop branch) requires: "php": "^8.3" in its
# composer.json and CACTI_PHP_VERSION_MINIMUM 8.3.0.
CACTI_1_3_MIN_PHP = (8, 3)

# Third-party, test and generated trees: not the plugin's own schema or setup.
EXCLUDED_DIRS = re.compile(r"(^|/)(tests?|vendor|node_modules|\.github|docs|locales)/")
SOURCE_SUFFIXES = (".php", ".inc", ".sql")
HISTORY_FILES = ("CHANGELOG.md", "CHANGELOG", "CHANGES.md", "CHANGES", "README.md")


def finding(check, severity, message, file=None, line=None, ref=None):
    return {"check": check, "severity": severity, "message": message, "file": file, "line": line, "ref": ref}


# ---------------------------------------------------------------------------
# Versions
# ---------------------------------------------------------------------------

_VERSION = re.compile(r"^v?(\d+(?:\.\d+){0,3})$")


def parse_version(text):
    """Return a version tuple for "5.0.1" or "v5.0.1", else None."""
    m = _VERSION.match(text.strip()) if text else None
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def vkey(version):
    return tuple(version) + (0,) * (4 - len(version))


def vcmp(a, b):
    ka, kb = vkey(a), vkey(b)
    return (ka > kb) - (ka < kb)


def vstr(version):
    return ".".join(str(p) for p in version)


def bump_level(old, new):
    """The kind of bump from old to new, treating 5.0 as 5.0.0."""
    o, n = vkey(old), vkey(new)
    if n[0] != o[0]:
        return MAJOR
    if n[1] != o[1]:
        return MINOR
    return PATCH


def tag_version(tag):
    """The version a tag names: v5.0.1, 5.0.1 or release/5.0.1."""
    return parse_version(tag.rsplit("/", 1)[-1])


def compat_floor(compat):
    """Return (lowest Cacti version compat admits, uses operators). 1.2.x
    reads compat as one version; develop also takes space-separated
    constraints (plugin_valid_version_range())."""
    floor, operators = None, False
    for constraint in compat.split():
        m = re.match(r"^(<=|>=|<|>|=)?(\d[0-9A-Za-z._-]*)$", constraint)
        if not m:
            return None, True
        operators = operators or bool(m.group(1)) or len(compat.split()) > 1
        version = parse_version(m.group(2))
        if version is None:
            return None, operators
        if m.group(1) in (None, "", ">=", "=", ">") and (floor is None or vcmp(version, floor) > 0):
            floor = version
    return floor, operators


def upcoming_releases(latest):
    """The unreleased versions a plugin may target: the next patch on the
    latest release's line (1.2.32 after 1.2.31, built from the 1.2.x branch)
    and the first release of the next line (1.3.0, from develop)."""
    k = vkey(latest)
    return [(k[0], k[1], k[2] + 1), (k[0], k[1] + 1, 0)]


def upcoming_branch(version, latest):
    """The Cacti branch that will become an upcoming release."""
    k, v = vkey(latest), vkey(version)
    return f"{k[0]}.{k[1]}.x" if v[:2] == k[:2] else "develop"


def php_first_cacti(php):
    best = None
    for key, cacti in sorted(PHP_FIRST_CACTI.items()):
        if vcmp(key, php) <= 0:
            best = (key, cacti)
    return best


# ---------------------------------------------------------------------------
# Reading the plugin through git
# ---------------------------------------------------------------------------


def git(repo, *args, check=True):
    result = subprocess.run(["git", "-c", "core.quotePath=false", *args], cwd=repo, capture_output=True, check=False)
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


class GitTree:
    """The files of one commit, read without a checkout."""

    def __init__(self, repo, ref):
        self.repo, self.ref = repo, ref
        self._blobs = None
        self._cache = {}

    def blobs(self):
        if self._blobs is None:
            self._blobs = {}
            for entry in git(self.repo, "ls-tree", "-r", "-z", "--full-tree", self.ref).split(b"\0"):
                if not entry:
                    continue
                meta, _, path = entry.partition(b"\t")
                mode, kind, sha = meta.split()
                if kind == b"blob" and mode != b"120000":
                    self._blobs[path.decode(errors="replace")] = sha.decode()
        return self._blobs

    def exists(self, path):
        return path in self.blobs()

    def read(self, path):
        return self.read_many([path]).get(path)

    def read_many(self, paths):
        wanted = [p for p in paths if p in self.blobs() and p not in self._cache]
        if wanted:
            data = "\n".join(self.blobs()[p] for p in wanted).encode() + b"\n"
            out = subprocess.run(
                ["git", "cat-file", "--batch"], cwd=self.repo, input=data, capture_output=True, check=True
            ).stdout
            pos = 0
            for path in wanted:
                header_end = out.index(b"\n", pos)
                size = int(out[pos:header_end].split()[2])
                self._cache[path] = out[header_end + 1 : header_end + 1 + size].decode("utf-8", errors="replace")
                pos = header_end + 1 + size + 1
        return {p: self._cache[p] for p in paths if p in self._cache}

    def sources(self, root):
        """The plugin's own PHP and SQL files under root, as {path: text}."""
        prefix = f"{root}/" if root else ""
        paths = [
            p
            for p in self.blobs()
            if p.startswith(prefix) and p.endswith(SOURCE_SUFFIXES) and not EXCLUDED_DIRS.search(p[len(prefix) :])
        ]
        return self.read_many(paths)


def lines_of(text):
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


def line_at(text, offset):
    return text.count("\n", 0, offset) + 1


def join(root, name):
    return f"{root}/{name}" if root else name


# ---------------------------------------------------------------------------
# INFO
# ---------------------------------------------------------------------------


def parse_info(text):
    """Parse an INFO file as parse_ini_file() would for the [info] section.
    Returns ({key: (value, line)}, [(line, comment)])."""
    section, keys, comments = None, {}, []
    for n, raw in enumerate(lines_of(text), 1):
        line = raw.strip()
        if not line:
            continue
        if line[0] in ";#":
            comments.append((n, line))
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section == "info" and "=" in line:
            key, _, value = line.partition("=")
            value = value.strip()
            if len(value) > 1 and value[0] in "\"'" and value[-1] == value[0]:
                value = value[1:-1]
            else:
                value = re.split(r"\s;", value, maxsplit=1)[0].strip()
            keys[key.strip()] = (value, n)
    return keys, comments


# ---------------------------------------------------------------------------
# PHP floors
# ---------------------------------------------------------------------------

_PHP = r"\bPHP(?:\s+version)?\s*(?::\s*)?(\d+(?:\.\d+)?)(?:\.\d+)?"
FLOOR_PATTERNS = (
    re.compile(_PHP + r"\s+or\s+(?:later|newer|above|higher|greater)\b", re.I),
    re.compile(_PHP + r"\+(?![\w.])", re.I),
    re.compile(r"\bminimum\s+PHP(?:\s+version)?\s*(?::\s*)?(\d+\.\d+)", re.I),
    re.compile(r"^\|\s*PHP\s*\|\s*(?:>=\s*)?(\d+\.\d+)", re.I),
    re.compile(r"\brequires?\b(?P<between>[^;]*?)" + _PHP, re.I),
    re.compile(_PHP + r"\s+as\s+the\s+minimum\b", re.I),
    re.compile(r"\bPHP\s*>=\s*(\d+\.\d+)", re.I),
    re.compile(r"\b(?:minimum(?:\s+of)?|at\s+least)\s+PHP\s*(\d+\.\d+)", re.I),
)
# A CHANGELOG entry such as "Fix warnings on PHP 8.4+" names the PHP it
# fixes; there only require, minimum, at least and >= wording is a floor.
EXPLICIT_FLOOR_PATTERNS = tuple(FLOOR_PATTERNS[i] for i in (2, 4, 5, 6, 7))
# A clause about the test suite or CI states what is tested, not a floor.
FLOOR_CONTEXT_SKIP = re.compile(
    r"\b(?:tests?|tested|testing|CI|suite|coverage|xdebug|workflows?|matrix|lints?|experimental"
    r"|fix(?:es|ed)?|deprecat\w*|recommend\w*|added|no\s+longer|supports?)\b",
    re.I,
)
# "Cacti 1.2.32 requires PHP 8.2" states core's floor, not the plugin's.
CACTI_SUBJECT = re.compile(r"\bCacti(?:'s|’s)?(?:\s+(?:develop|own|itself|[\d.x]+))?\s*$", re.I)
CLAUSE_BREAK = re.compile(r"[;()]|\.(?=\s|$)|:\s")
SEGMENT_START = re.compile(r"^\s*(?:[-*+]\s|\d+\.\s|#|\||>)")


def segments(text, markdown):
    """Yield (first line number, [line numbers], joined text) for each
    paragraph or list item, so a sentence wrapped over lines stays whole."""
    current, numbers, fenced = [], [], False
    for n, raw in enumerate(lines_of(text), 1):
        if markdown and raw.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            if current:
                yield numbers, current
            current, numbers = [], []
            continue
        if fenced:
            continue
        if not raw.strip() or not markdown or SEGMENT_START.match(raw):
            if current:
                yield numbers, current
            current, numbers = [], []
        if raw.strip():
            current.append(raw.strip())
            numbers.append(n)
    if current:
        yield numbers, current


def floor_statements(text, markdown=True, explicit=False):
    """Return [(line, version tuple, excerpt)] for each PHP floor stated;
    explicit reads only require, minimum, at least and >= wording."""
    patterns = EXPLICIT_FLOOR_PATTERNS if explicit else FLOOR_PATTERNS
    found = []
    for numbers, parts in segments(text, markdown):
        joined = " ".join(parts)
        starts, pos = [], 0
        for part in parts:
            starts.append(pos)
            pos += len(part) + 1
        bounds = [0] + [m.end() for m in CLAUSE_BREAK.finditer(joined)] + [len(joined)]
        for start, end in zip(bounds, bounds[1:], strict=False):
            clause = joined[start:end]
            if FLOOR_CONTEXT_SKIP.search(clause):
                continue
            for pattern in patterns:
                m = pattern.search(clause)
                if not m:
                    continue
                if "between" in pattern.groupindex:
                    before = clause[: m.start()]
                    if CACTI_SUBJECT.search(before) or re.search(
                        r"\b(?:extension|library|package)\b", m.group("between"), re.I
                    ):
                        continue
                version = parse_version(m.groups()[-1])
                offset = start + m.start()
                index = max(i for i, s in enumerate(starts) if s <= offset)
                found.append((numbers[index], version, clause.strip()[:120]))
                break
    return found


def composer_floor(text):
    try:
        constraint = json.loads(text).get("require", {}).get("php")
    except (ValueError, AttributeError):
        return None
    if not isinstance(constraint, str):
        return None
    versions = [parse_version(v) for v in re.findall(r"(?<!\d)\d+\.\d+", constraint)]
    versions = [v for v in versions if v]
    return min(versions, key=vkey) if versions else None


_VID = r"(\d)(\d\d)(\d\d)\b"
_VC = r"version_compare\(\s*(?:PHP_VERSION|phpversion\(\))\s*,\s*['\"](\d+)\.(\d+)[^'\"]*['\"]"
_GE = r"\s*,\s*['\"](?:>=|ge)['\"]\s*\)"
# Two shapes refuse an older PHP. A "below" test (PHP_VERSION_ID < 80200,
# a negated >= check, PHP_MAJOR_VERSION < 8) counts only when its block
# refuses: returns false, dies, exits, throws or logs or raises a message.
# A ">=" test counts only when it is returned, as a check_config or support
# helper does. A feature switch such as "if (PHP_VERSION_ID < 80300) {
# polyfill }" or "if (PHP_VERSION_ID >= 80100) { ... }" is not a floor.
BELOW, RETURNED = "below", "returned"
GUARD_PATTERNS = (
    (re.compile(r"PHP_VERSION_ID\s*\)?\s*<\s*" + _VID), BELOW),
    (re.compile(r"\b" + _VID[:-2] + r"\s*>\s*\(?\s*PHP_VERSION_ID"), BELOW),
    (re.compile(r"!\s*\(\s*(?:\([^()]*\?\?\s*)?PHP_VERSION_ID\s*\)?\s*>=\s*" + _VID), BELOW),
    (re.compile(r"\bPHP_MAJOR_VERSION\s*<\s*(\d+)\b"), BELOW),
    (re.compile(_VC + r"\s*,\s*['\"](?:<|lt)['\"]"), BELOW),
    (re.compile(_VC + r"\s*\)\s*<\s*0"), BELOW),
    (re.compile(_VC + r"\s*\)\s*===?\s*-1"), BELOW),
    (re.compile(r"!\s*" + _VC + _GE), BELOW),
    (re.compile(_VC + _GE + r"\s*===?\s*false\b"), BELOW),
    (re.compile(r"PHP_VERSION_ID\s*\)?\s*>=\s*" + _VID), RETURNED),
    (re.compile(_VC + r"\s*,\s*['\"](?:>=|ge)['\"]"), RETURNED),
    (re.compile(_VC + r"\s*\)\s*>=\s*0"), RETURNED),
)
# Cacti calls plugin_NAME_install and plugin_NAME_check_config and nothing else
# (lib/plugins.php): _enable, _upgrade and _check_upgrade are never called.
INSTALL_HOOK = re.compile(r"plugin_\w+?_(?:install|check_config)")
FUNCTION_DECL = re.compile(r"\bfunction\s+&?\s*([A-Za-z_]\w*)\s*\(")
CLOSURE = re.compile(r"\bfunction\b\s*&?\s*(?:[A-Za-z_]\w*\s*)?\(")
IF_OPEN = re.compile(r"\b(?:else)?if\s*\(")
HEREDOC = re.compile(r"<<<[ \t]*(['\"]?)([A-Za-z_]\w*)\1\r?\n")


def _blank(buf, start, end):
    for i in range(start, end):
        if buf[i] not in "\r\n":
            buf[i] = " "


def php_views(text):
    """Two copies of PHP source with the same offsets and line numbers: one
    with comments blanked, one with comments and the contents of strings and
    heredocs blanked too. Patterns that read a string, such as the '8.2' of a
    version_compare(), use the first; structure (braces, calls, statements)
    uses the second, so nothing in a comment or a string can be mistaken for
    code."""
    code, skeleton = list(text), list(text)
    size, i = len(text), 0
    while i < size:
        char = text[i]
        if text.startswith("//", i) or (char == "#" and not text.startswith("#[", i)):
            end = text.find("\n", i)
            end = size if end < 0 else end
            stop = text.find("?>", i, end)
            end = end if stop < 0 else stop
            _blank(code, i, end)
            _blank(skeleton, i, end)
            i = end
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            end = size if end < 0 else end + 2
            _blank(code, i, end)
            _blank(skeleton, i, end)
            i = end
        elif char in "'\"`":
            end = i + 1
            while end < size and text[end] != char:
                end += 2 if text[end] == "\\" else 1
            _blank(skeleton, i + 1, min(end, size))
            i = end + 1
        elif text.startswith("<<<", i) and (m := HEREDOC.match(text, i)):
            closing = re.compile(r"^[ \t]*" + re.escape(m.group(2)) + r"\b", re.M).search(text, m.end())
            end = closing.start() if closing else size
            _blank(skeleton, m.end(), end)
            i = end
        else:
            i += 1
    return "".join(code), "".join(skeleton)


def match_close(text, start, opener, closer):
    """Index of the bracket that closes the one at text[start], or -1."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == opener:
            depth += 1
        elif text[i] == closer:
            depth -= 1
            if depth == 0:
                return i
    return -1


def signature_end(text, start):
    """Index of the '{', ';' or '}' that follows a parameter list (past any
    return type or use clause), or the end of the text."""
    m = re.compile(r"[{};]").search(text, start)
    return m.start() if m else len(text)


def php_functions(skeleton):
    """Named functions declared outside any other function body, as
    (name, declaration start, body open brace, body close brace) in order.
    Closures and functions declared inside a body belong to that body."""
    found, pos = [], 0
    while m := FUNCTION_DECL.search(skeleton, pos):
        pos = m.end()
        close_paren = match_close(skeleton, m.end() - 1, "(", ")")
        if close_paren < 0:
            continue
        brace = signature_end(skeleton, close_paren + 1)
        if brace >= len(skeleton) or skeleton[brace] != "{":
            continue
        close = match_close(skeleton, brace, "{", "}")
        close = len(skeleton) - 1 if close < 0 else close
        found.append((m.group(1), m.start(), brace, close))
        pos = close + 1
    return found


def without_nested_functions(skeleton, functions):
    """The skeleton with every closure and nested named function inside a
    function body blanked, so a return or a call in one is not the body's."""
    flat = list(skeleton)
    for _name, _start, brace, close in functions:
        pos = brace + 1
        while (m := CLOSURE.search(skeleton, pos, close)) is not None:
            close_paren = match_close(skeleton, m.end() - 1, "(", ")")
            body = signature_end(skeleton, close_paren + 1) if close_paren >= 0 else close
            if body >= close or skeleton[body] != "{":
                pos = m.end()
                continue
            end = match_close(skeleton, body, "{", "}")
            end = close if end < 0 else end
            _blank(flat, m.start(), end + 1)
            pos = end + 1
    return "".join(flat)


def statement_end(text, start):
    """Index of the ';' that ends the statement starting at start."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] in "([{":
            depth += 1
        elif text[i] in ")]}":
            depth -= 1
        elif text[i] == ";" and depth <= 0:
            return i
    return len(text)


def php_ifs(flat, first, last):
    """The if and elseif statements between first and last as dicts: the
    condition span, the controlled block's interior text, and the statement
    that follows the whole if."""
    found, pos = [], first
    while (m := IF_OPEN.search(flat, pos, last)) is not None:
        pos = m.end()
        close_paren = match_close(flat, m.end() - 1, "(", ")")
        if close_paren < 0:
            continue
        i = close_paren + 1
        while i < last and flat[i].isspace():
            i += 1
        if i >= last or flat[i] == ":":
            continue
        if flat[i] == "{":
            end = match_close(flat, i, "{", "}")
            if end < 0:
                continue
            block, after = flat[i + 1 : end], end + 1
        else:
            end = statement_end(flat, i)
            block, after = flat[i : end + 1], end + 1
        found.append({"start": m.start(), "cond": (m.end(), close_paren), "block": block, "after": flat[after:last]})
    return found


def top_level(text):
    """Text with everything inside nested braces blanked, so a refusal that
    only some paths reach does not count as the block's own."""
    out, depth = [], 0
    for char in text:
        if char == "{":
            depth += 1
            out.append(" ")
        elif char == "}":
            depth -= 1
            out.append(" ")
        else:
            out.append(char if depth == 0 or char in "\r\n" else " ")
    return "".join(out)


def split_top(text, separator):
    """Split on a separator that sits outside any parentheses, as (start, end) spans."""
    spans, depth, start, i = [], 0, 0, 0
    while i < len(text):
        if text[i] in "([":
            depth += 1
        elif text[i] in ")]":
            depth -= 1
        elif depth == 0 and text.startswith(separator, i):
            spans.append((start, i))
            start, i = i + len(separator), i + len(separator) - 1
        i += 1
    spans.append((start, len(text)))
    return spans


def calls_to(text, name):
    """(start, end) of each call of the plain function `name`, with its arguments."""
    spans = []
    for m in re.finditer(r"(?<![\w$>:])" + re.escape(name) + r"\s*\(", text):
        if re.search(r"\bfunction\s*&?\s*$", text[max(0, m.start() - 20) : m.start()]):
            continue
        end = match_close(text, m.end() - 1, "(", ")")
        if end >= 0:
            spans.append((m.start(), end + 1))
    return spans


def mark_calls(text, name, variable=None):
    """The text with each call of `name`, and each use of `variable`, as "@H"."""
    for start, end in reversed(calls_to(text, name)):
        text = text[:start] + "@H" + text[end:]
    if variable:
        text = re.sub(re.escape(variable) + r"(?!\w)", "@H", text)
    return text


NEGATIVE = re.compile(r"!@H|@H===?false|false===?@H")


def refuses_when_false(condition, name, variable=None):
    """True when the condition is true exactly because the helper said no:
    "!h()", "h() === false", "h() == false", "false === h()", alone or as one
    of several alternatives joined by "||"."""
    marked = mark_calls(condition, name, variable)
    for start, end in split_top(marked, "||"):
        part = re.sub(r"[\s()]", "", marked[start:end])
        if NEGATIVE.fullmatch(part):
            return True
    return False


def passes_when_true(condition, name, variable=None):
    """True when the condition is just the helper's result."""
    return re.sub(r"[\s()]", "", mark_calls(condition, name, variable)) == "@H"


def at_top(body, offset):
    """True when offset is not inside any braces of body."""
    return body.count("{", 0, offset) == body.count("}", 0, offset)


def block_refuses(block, hook, returns=True):
    """True when the block, at its own level, refuses: returns false, dies,
    exits or throws. A bare return (or null, or 0) refuses too, but only in a
    check_config hook that otherwise returns true, since Cacti reads that
    hook's result as true or false and an install hook's only as exactly false."""
    own = top_level(block)
    if re.search(r"(?<![\w$])(?:die|exit|throw)\b", own, re.I):
        return True
    if not returns:
        return False
    if re.search(r"\breturn\s+false\s*;", own, re.I):
        return True
    name, body = hook
    return (
        name.endswith("_check_config")
        and bool(re.search(r"\breturn\s+true\s*;", body, re.I))
        and bool(re.search(r"\breturn\s*(?:null|0)?\s*;", own, re.I))
    )


def hook_refuses(hook, name):
    """True when the hook (name, text) refuses on the helper `name` returning
    false: an if on the call, or on a variable it was stored in, whose block
    refuses; the same if with a block that returns true followed by a return
    false; or, in check_config, returning the helper's result."""
    hook_name, body = hook
    ifs = [f for f in php_ifs(body, 0, len(body)) if at_top(body, f["start"])]
    for found in ifs:
        condition = body[found["cond"][0] : found["cond"][1]]
        if refuses_when_false(condition, name) and block_refuses(found["block"], hook):
            return True
        if (
            passes_when_true(condition, name)
            and re.fullmatch(r"\s*return\s+true\s*;?\s*", top_level(found["block"]), re.I)
            and re.match(r"\s*return\s+false\s*;", found["after"], re.I)
        ):
            return True
    for m in re.finditer(r"(\$\w+)\s*=\s*(?=(?<![\w$>:])" + re.escape(name) + r"\s*\()", body):
        call = calls_to(body[m.end() :], name)
        if not call or call[0][0] != 0 or not re.match(r"\s*;", body[m.end() + call[0][1] :]):
            continue
        stored = m.end() + call[0][1]
        for found in ifs:
            if found["cond"][0] < stored or re.search(
                re.escape(m.group(1)) + r"\s*=(?!=)", body[stored : found["cond"][0]]
            ):
                continue
            condition = body[found["cond"][0] : found["cond"][1]]
            if refuses_when_false(condition, name, m.group(1)) and block_refuses(found["block"], hook):
                return True
    if hook_name.endswith("_check_config"):
        stored = re.findall(r"(\$\w+)\s*=\s*(?<![\w$>:])" + re.escape(name) + r"\s*\(", body)
        for m in re.finditer(r"\breturn\b", body):
            if not at_top(body, m.start()):
                continue
            text = body[m.end() : statement_end(body, m.end())]
            for variable in (None, *stored):
                expression = mark_calls(text, name, variable)
                expression = re.sub(r"[\s()]", "", re.sub(r"\(\s*bool\s*\)", "", expression))
                if "||" not in expression and "@H" in expression.split("&&"):
                    return True
    return False


class PhpSource:
    """setup.php parsed enough to tell what a hook refuses on."""

    def __init__(self, text):
        self.code, skeleton = php_views(text)
        self.functions = php_functions(skeleton)
        self.flat = without_nested_functions(skeleton, self.functions)

    def function_at(self, offset):
        """The function whose body holds offset, or None for top-level code."""
        return next((f for f in self.functions if f[2] <= offset <= f[3]), None)

    def hooks(self):
        for name, _start, brace, close in self.functions:
            if INSTALL_HOOK.fullmatch(name):
                yield name, self.flat[brace + 1 : close]

    def helper_refuses(self, name):
        """True when an install, enable, upgrade or check_config hook refuses
        on the helper `name`. A helper that nothing calls, that only a
        non-hook function calls, or that only gates a require_once is not a
        guard."""
        return any(hook_refuses(hook, name) for hook in self.hooks())

    def enforced(self, offset, kind):
        """True when the version test at offset refuses an older PHP."""
        function = self.function_at(offset)
        if function is None:
            # Top-level functions are bound before the file runs, so only
            # stopping the script refuses; a top-level return does not.
            if kind == RETURNED:
                return False
            return any(
                self.controls(found, offset, self.flat) and block_refuses(found["block"], ("", ""), returns=False)
                for found in php_ifs(self.flat, 0, len(self.flat))
            )
        name = function[0]
        body = self.flat[function[2] + 1 : function[3]]
        local = offset - function[2] - 1
        if not at_top(body, local):
            return False
        hook = INSTALL_HOOK.fullmatch(name)
        if kind == RETURNED:
            return bool(hook) or self.helper_refuses(name)
        for found in php_ifs(body, 0, len(body)):
            if self.controls(found, local, body):
                if not at_top(body, found["start"]):
                    return False
                return block_refuses(found["block"], (name, body)) and (bool(hook) or self.helper_refuses(name))
        return False

    @staticmethod
    def controls(found, offset, text):
        """True when the if's condition holds the version test at offset as
        a whole alternative, not one half of an &&."""
        start, stop = found["cond"]
        if not start <= offset < stop:
            return False
        condition = text[start:stop]
        first, last = next(
            (a, b) for a, b in split_top(condition, "||") if a <= offset - start < b or b == len(condition)
        )
        return len(split_top(condition[first:last], "&&")) == 1


def returned_comparison(flat, m):
    """True when the ">=" test is the value a return statement hands back:
    "return (...) >= N;", optionally behind "$v ??" and before "&&" or a
    closing parenthesis, not negated, not in a ternary."""
    line_start = flat.rfind("\n", 0, m.start()) + 1
    before = flat[line_start : m.start()]
    after = flat[m.end() : flat.find(";", m.end()) if ";" in flat[m.end() :] else len(flat)]
    return bool(
        re.fullmatch(r"\s*return\s*[(\s]*(?:\$\w+(?:\[[^\]]*\])*\s*\?\?\s*)?", before)
        and re.fullmatch(r"[\s)]*(?:&&.*)?", after, re.S)
    )


def guard_floor(setup_text):
    """The PHP version setup.php refuses below, as (version, line)."""
    source = PhpSource(setup_text)
    best = None
    for pattern, kind in GUARD_PATTERNS:
        for m in pattern.finditer(source.code):
            if source.flat[m.start()].isspace() or source.flat[m.start()] != source.code[m.start()]:
                continue
            if kind == RETURNED and not returned_comparison(source.flat, m):
                continue
            if not source.enforced(m.start(), kind):
                continue
            version = (int(m.group(1)), int(m.group(2)) if m.lastindex and m.lastindex >= 2 else 0)
            if best is None or vcmp(version, best[0]) > 0:
                best = (version, line_at(setup_text, m.start()))
    return best


def php_minor(version):
    """Compare PHP floors as major.minor: php = 8 is 8.0, 8.1.3 is 8.1."""
    return (version[0], version[1] if len(version) > 1 else 0) if version else None


def stated_floors(tree, root, info_comments, version=None):
    """Every PHP floor the plugin states outside its INFO php key, as
    [(source, file, line, version)]. Only the CHANGELOG section of the
    current version counts, since older sections record earlier floors."""
    floors = []
    info = join(root, "INFO")
    for n, comment in info_comments:
        for line, floor, _ in floor_statements(comment.lstrip(";# "), markdown=False):
            floors.append(("INFO comment", info, n + line - 1, floor))
    composer = tree.read(join(root, "composer.json"))
    if composer is not None:
        floor = composer_floor(composer)
        if floor:
            n = next((i for i, text in enumerate(lines_of(composer), 1) if '"php"' in text), None)
            floors.append(("composer.json require.php", join(root, "composer.json"), n, floor))
    readme = tree.read(join(root, "README.md"))
    if readme is not None:
        for line, floor, _ in floor_statements(readme):
            floors.append(("README", join(root, "README.md"), line, floor))
    history = history_file(tree, root)
    if history and version and not history.endswith("README.md"):
        section = changelog_section(tree.read(history), version)
        for line, text in section[1] if section else []:
            for _, floor, _ in floor_statements(text, markdown=False, explicit=True)[:1]:
                floors.append(("CHANGELOG", history, line, floor))
    return [(source, path, line, php_minor(floor)) for source, path, line, floor in floors if floor]


# ---------------------------------------------------------------------------
# CHANGELOG and README
# ---------------------------------------------------------------------------

SECTION = re.compile(r"^\s*(?:-{2,}\s*|#{1,4}\s+)\[?(?:v|version\s+)?(\d+(?:\.\d+){1,3})\]?(?:\s*-{2,})?(?:\s|$)", re.I)


def history_file(tree, root):
    for name in HISTORY_FILES:
        path = join(root, name)
        text = tree.read(path)
        if text is not None and any(SECTION.match(line) for line in lines_of(text)):
            return path
    return None


def changelog_section(text, version):
    """Return (header line, [(line, text)]) for version's section, or None."""
    lines = lines_of(text)
    for i, line in enumerate(lines):
        m = SECTION.match(line)
        if m and vcmp(parse_version(m.group(1)), version) == 0:
            body = []
            for j in range(i + 1, len(lines)):
                if SECTION.match(lines[j]):
                    break
                body.append((j + 1, lines[j]))
            return i + 1, body
    return None


SOURCE_BRANCH_ROW = re.compile(
    r"^\|\s*\[?Source branch\]?(?:\([^)]*\))?\s*\|\s*v?(\d+(?:\.\d+)+)\s*\|\s*v?(\d+(?:\.\d+)+)?", re.I
)
BRANCH_PHRASE = re.compile(r"\b(?:this|the)\s+v?(\d+\.\d+(?:\.\d+)?)\s+(?:source|development|dev)\s+branch\b", re.I)


def same_prefix(claimed, actual):
    """True when actual matches claimed to claimed's precision: README "4.0"
    for INFO 4.0.1 is fine, "3.0" is not."""
    return vkey(actual)[: len(claimed)] == vkey(claimed)[: len(claimed)]


def readme_claims(text, version, compat):
    found = []
    for n, line in enumerate(lines_of(text), 1):
        m = SOURCE_BRANCH_ROW.match(line.strip())
        if m:
            claimed = parse_version(m.group(1))
            if claimed and vcmp(claimed, version) != 0:
                found.append(
                    (n, f"The README's source branch row says version {m.group(1)}; INFO says {vstr(version)}")
                )
            if m.group(2) and compat and parse_version(m.group(2)) and vcmp(parse_version(m.group(2)), compat) != 0:
                found.append((n, f"The README's source branch row says compat {m.group(2)}; INFO says {vstr(compat)}"))
        for m in BRANCH_PHRASE.finditer(line):
            claimed = parse_version(m.group(1))
            if claimed and not same_prefix(claimed, version):
                found.append((n, f"The README describes \"{m.group(0)}\"; INFO says version {vstr(version)}"))
    return found


# ---------------------------------------------------------------------------
# Cacti releases
# ---------------------------------------------------------------------------


def api_get(url, token):
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "cacti-plugin-release-checks",
        },
    )
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def cacti_releases(token):
    """Return (released versions, latest release, note on the source)."""
    try:
        latest = tag_version(api_get(f"{API}/repos/Cacti/cacti/releases/latest", token)["tag_name"])
        refs = api_get(f"{API}/repos/Cacti/cacti/git/matching-refs/tags/release/", token)
        released = {tag_version(r["ref"]) for r in refs}
        released.discard(None)
        if latest is None or latest not in released:
            raise ValueError("the latest release has no release/ tag")
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as exc:
        released = {parse_version(v) for v in PINNED_RELEASES}
        return (
            released,
            parse_version(PINNED_LATEST),
            (
                f"The Cacti release list could not be read from the GitHub API ({exc}); "
                f"the pinned list was used instead (latest {PINNED_LATEST})"
            ),
        )
    released |= {parse_version(v) for v in PINNED_RELEASES}
    return released, latest, None


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------


def plugin_facts(tree, info_path):
    """Read INFO and the PHP floors at one commit."""
    text = tree.read(info_path)
    if text is None:
        return None
    keys, comments = parse_info(text)
    root = str(PurePosixPath(info_path).parent)
    root = "" if root == "." else root
    php_value = keys.get("php", (None, None))
    version = parse_version(keys.get("version", ("", 0))[0])
    return {
        "root": root,
        "keys": keys,
        "version": version,
        "compat": compat_floor(keys["compat"][0])[0] if "compat" in keys else None,
        "php": php_minor(parse_version(php_value[0])) if php_value[0] else None,
        "floors": stated_floors(tree, root, comments, version),
    }


def effective_floor(facts):
    if facts["php"]:
        return facts["php"]
    versions = [f[3] for f in facts["floors"]]
    return max(versions, key=vkey) if versions else None


def lint(tree, info_path, releases, base_tree=None, tag=None):
    found = []
    facts = plugin_facts(tree, info_path)
    if facts is None:
        return [finding("info", ERROR, f"{info_path} does not exist")]
    keys, root = facts["keys"], facts["root"]

    version = facts["version"]
    if "version" not in keys:
        found.append(finding("info", ERROR, "INFO has no version", info_path))
    elif version is None:
        found.append(
            finding(
                "info",
                ERROR,
                f"INFO version {keys['version'][0]!r} is not a version like 1.2 or 1.2.3",
                info_path,
                keys["version"][1],
            )
        )

    released, latest, note = releases
    if note:
        found.append(finding("info", WARNING, note))
    if "compat" not in keys:
        found.append(
            finding("info", ERROR, "INFO has no compat, so Cacti treats the plugin as a legacy plugin", info_path)
        )
    else:
        value, line = keys["compat"]
        floor, operators = compat_floor(value)
        if floor is None:
            found.append(finding("info", ERROR, f"INFO compat {value!r} is not a Cacti version", info_path, line))
        else:
            upcoming = upcoming_releases(latest)
            if vcmp(floor, latest) > 0 and vkey(floor) in {vkey(u) for u in upcoming}:
                found.append(
                    finding(
                        "info",
                        NOTICE,
                        f"INFO compat {value} targets the next Cacti release; the latest release is "
                        f"{vstr(latest)}, so the plugin installs only once {vstr(floor)} is out",
                        info_path,
                        line,
                    )
                )
            elif vcmp(floor, latest) > 0:
                found.append(
                    finding(
                        "info",
                        ERROR,
                        f"INFO compat {value} is beyond the next Cacti release on any active line "
                        f"({', '.join(vstr(u) for u in upcoming)}; latest release {vstr(latest)}); "
                        "Cacti refuses to install the plugin",
                        info_path,
                        line,
                    )
                )
            elif floor not in released:
                found.append(
                    finding("info", WARNING, f"INFO compat {value} names no Cacti release tag", info_path, line)
                )
            if operators:
                found.append(
                    finding(
                        "info",
                        WARNING,
                        f"INFO compat {value!r} uses version constraints, which only Cacti 1.3 reads; "
                        "Cacti 1.2.x compares compat as one plain version and misreads the operators, "
                        "so a 1.2.x release older than the floor may still install the plugin",
                        info_path,
                        line,
                    )
                )

    found += lint_php(tree, facts, info_path)

    version_changed = True
    if base_tree is not None:
        base = plugin_facts(base_tree, info_path)
        version_changed = base is None or base["version"] != version
    if version and version_changed:
        found += lint_history(tree, root, version, facts["compat"], tag)
    if tag and version and (tag_version(tag) is None or vcmp(tag_version(tag), version) != 0):
        found.append(
            finding(
                "version",
                ERROR,
                f"Tag {tag} does not match INFO version {vstr(version)}",
                info_path,
                keys["version"][1],
            )
        )
    return found


def lint_php(tree, facts, info_path):
    found = []
    keys, root, floors = facts["keys"], facts["root"], facts["floors"]
    if "php" in keys and facts["php"] is None:
        found.append(
            finding("php", ERROR, f"INFO php {keys['php'][0]!r} is not a version like 8.2", info_path, keys["php"][1])
        )
    declared = facts["php"]
    distinct = {vkey(f[3]) for f in floors}
    if len(distinct) > 1:
        where = "; ".join(f"{vstr(f[3])} in {f[0]} ({f[1]}:{f[2]})" for f in floors)
        found.append(finding("php", ERROR, f"The stated PHP floors disagree: {where}", floors[0][1], floors[0][2]))
    if declared:
        for source, path, line, version in floors:
            if vcmp(version, declared) != 0:
                found.append(
                    finding(
                        "php",
                        ERROR,
                        f"{source} states PHP {vstr(version)}, but INFO php is {vstr(declared)}",
                        path,
                        line,
                    )
                )
    elif floors:
        source, path, line, version = max(floors, key=lambda f: vkey(f[3]))
        found.append(
            finding(
                "php",
                NOTICE,
                f"{source} states PHP {vstr(version)} or later, but INFO declares no php key; "
                f"add php = {vstr(version)} to INFO",
                info_path,
            )
        )

    floor = effective_floor(facts)
    setup_path = join(root, "setup.php")
    setup = tree.read(setup_path)
    guard = guard_floor(setup) if setup is not None else None
    if floor and guard is None:
        origin = "INFO php" if declared else next(f"{f[0]} ({f[1]}:{f[2]})" for f in floors if vcmp(f[3], floor) == 0)
        found.append(
            finding(
                "php",
                ERROR,
                f"{origin} sets a PHP {vstr(floor)} floor, but setup.php does not enforce it; "
                "refuse install and check_config below it (PHP_VERSION_ID >= "
                f"{floor[0]}{floor[1]:02d}00), as thold and audit do",
                setup_path,
            )
        )
    elif floor and guard and vcmp(guard[0], floor) != 0:
        found.append(
            finding(
                "php",
                ERROR,
                f"setup.php enforces PHP {vstr(guard[0])}, but the stated floor is {vstr(floor)}",
                setup_path,
                guard[1],
            )
        )
    elif guard and not floor:
        found.append(
            finding(
                "php",
                NOTICE,
                f"setup.php enforces PHP {vstr(guard[0])}; add php = {vstr(guard[0])} to INFO",
                setup_path,
                guard[1],
            )
        )

    floor = floor or (guard[0] if guard else None)
    if floor and facts["compat"]:
        first = php_first_cacti(floor)
        if first and vcmp(facts["compat"], first[1]) < 0:
            found.append(
                finding(
                    "php",
                    ERROR,
                    f"INFO compat {vstr(facts['compat'])} admits Cacti releases that do not run on "
                    f"PHP {vstr(floor)}; the first Cacti release supporting PHP {vstr(first[0])} is "
                    f"{vstr(first[1])}. Raise compat to {vstr(first[1])} or lower the PHP floor",
                    info_path,
                    keys["compat"][1],
                )
            )
    return found


def lint_history(tree, root, version, compat, tag):
    found = []
    history = history_file(tree, root)
    if history is None:
        found.append(finding("changelog", WARNING, "No CHANGELOG with version sections was found"))
    elif changelog_section(tree.read(history), version) is None:
        found.append(finding("changelog", ERROR, f"{history} has no section for version {vstr(version)}", history))
    readme_path = join(root, "README.md")
    readme = tree.read(readme_path)
    if readme is not None:
        for line, message in readme_claims(readme, version, compat):
            found.append(finding("readme", ERROR, message, readme_path, line))
    return found


# ---------------------------------------------------------------------------
# semver
# ---------------------------------------------------------------------------

REALM = re.compile(
    r"api_plugin_register_realm\([^,()]+,\s*['\"]([^'\"]+)['\"]\s*,\s*(?:__(?:esc)?\(\s*)?['\"]([^'\"]+)['\"]"
)
HOOK = re.compile(
    r"api_plugin_register_hook\([^,()]+,\s*['\"](\w+)['\"]\s*,\s*['\"](\w+)['\"]\s*,\s*['\"]([^'\"]+)['\"]"
)
CREATE_TABLE = re.compile(r"\bCREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`'\"]?(\w+)[`'\"]?", re.I)
TABLE_CREATE = re.compile(r"\b(?:api_plugin_)?db_table_create\s*\(\s*(?:['\"]\w+['\"]\s*,\s*)?['\"](\w+)['\"]\s*,")
ADD_COLUMN_CALL = re.compile(
    r"\b(?:api_plugin_)?db_add_column\s*\(\s*(?:['\"]\w+['\"]\s*,\s*)?['\"](\w+)['\"]\s*,\s*(?:array\s*\(|\[)\s*['\"]name['\"]\s*=>\s*['\"](\w+)['\"]"
)
ADD_COLUMN_SQL = re.compile(
    r"\bALTER\s+TABLE\s+[`]?(\w+)[`]?\s+ADD\s+(?:COLUMN\s+)?(?:IF\s+NOT\s+EXISTS\s+)?[`]?(\w+)[`]?\s+(?!INDEX|KEY|UNIQUE|PRIMARY|CONSTRAINT|FOREIGN)\w"
)
# Upper case only (except DROP TABLE), so prose such as "change the value"
# in a comment or message does not match.
BREAKING_SQL = re.compile(
    r"\b(?i:DROP\s+TABLE)\b(?!\s+IF\s+EXISTS\s+[`'\"]?\w*(?:te?mp)\w*)"
    r"|\bDROP\s+COLUMN\b|\bALTER\s+TABLE\s+[`'\"]?\w+[`'\"]?\s+DROP\s+(?!INDEX|KEY|PRIMARY|FOREIGN|CONSTRAINT)"
    r"|\bRENAME\s+(?:TABLE|COLUMN|TO)\b"
    r"|\bdb_remove_column\s*\(|\bapi_plugin_db_drop"
)
# "CHANGE old new TYPE" renames a column only when the two names differ;
# "CHANGE c c INT" just modifies it.
CHANGE_COLUMN = re.compile(
    r"\bCHANGE\s+(?:COLUMN\s+)?`?(\w+)`?\s+`?(\w+)`?\s+"
    r"(?i:[a-z]*(?:INT|CHAR|TEXT|BLOB|DATE|TIME|DOUBLE|FLOAT|DECIMAL|ENUM))"
)


def breaks_schema(text):
    if BREAKING_SQL.search(text):
        return True
    return any(m.group(1).lower() != m.group(2).lower() for m in CHANGE_COLUMN.finditer(text))


FUNCTION_DEF = re.compile(
    r"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*function\s+&?(\w+)\s*\(", re.M
)
TEMPLATE_PATH = re.compile(r"(^|/)templates?/")


def collect(sources, pattern, groups):
    """{key: (path, line)} for each match, key being the chosen groups."""
    found = {}
    for path, text in sources.items():
        for m in pattern.finditer(text):
            key = tuple(m.group(g) for g in groups)
            found.setdefault(key, (path, line_at(text, m.start())))
    return found


def realms(sources):
    """[(set of files, display name, path, line)]; Cacti matches a realm to
    an existing one by any shared file (api_plugin_register_realm())."""
    out = []
    for (files, display), (path, line) in collect(sources, REALM, (1, 2)).items():
        out.append(({f.strip() for f in files.split(",") if f.strip()}, display, path, line))
    return out


def settings_keys(tree, root, sources):
    """Setting names defined by the config_settings hook callback."""
    keys = {}
    for (hook, func, file), _ in collect(sources, HOOK, (1, 2, 3)).items():
        if hook != "config_settings":
            continue
        path = join(root, file)
        text = sources.get(path) or tree.read(path)
        if not text:
            continue
        m = re.search(r"function\s+" + re.escape(func) + r"\s*\(", text)
        if not m:
            continue
        nxt = re.search(r"^function\s", text[m.end() :], re.M)
        body_end = m.end() + nxt.start() if nxt else len(text)
        body = text[m.start() : body_end]
        openers = list(re.finditer(r"['\"](\w+)['\"]\s*=>\s*(?:array\s*\(|\[)", body))
        for i, opener in enumerate(openers):
            stop = openers[i + 1].start() if i + 1 < len(openers) else len(body)
            chunk = body[opener.end() : stop]
            method = re.search(r"['\"]method['\"]\s*=>\s*['\"](\w+)", chunk)
            if "friendly_name" in chunk and method and method.group(1) != "spacer":
                keys.setdefault(opener.group(1), (path, line_at(text, m.start() + opener.start())))
    return keys


def schema(sources):
    tables = {k[0]: v for k, v in collect(sources, CREATE_TABLE, (1,)).items()}
    for key, where in collect(sources, TABLE_CREATE, (1,)).items():
        tables.setdefault(key[0], where)
    columns = collect(sources, ADD_COLUMN_CALL, (1, 2))
    for key, where in collect(sources, ADD_COLUMN_SQL, (1, 2)).items():
        columns.setdefault(key, where)
    return tables, columns


def cli_entry_points(sources):
    return {p for p, t in sources.items() if re.search(r"cli_check\.php", t)}


def added_lines(repo, old, new, paths):
    """Yield (path, line number, text) for each line the diff adds."""
    if not paths:
        return
    diff = git(
        repo,
        "diff",
        "-U0",
        "--text",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--src-prefix=a/",
        "--dst-prefix=b/",
        old,
        new,
        "--",
        *paths,
    ).decode("utf-8", errors="replace")
    path, line = None, 0
    for raw in diff.split("\n"):
        if raw.startswith("+++ "):
            path = raw[6:] if raw.startswith("+++ b/") else None
        elif raw.startswith("@@"):
            m = re.match(r"@@ -\d+(?:,\d+)? \+(\d+)", raw)
            line = int(m.group(1)) if m else 0
        elif raw.startswith("+") and path:
            yield path, line, raw[1:]
            line += 1


def enclosing_function(text, line):
    name = None
    for m in FUNCTION_DEF.finditer(text):
        if line_at(text, m.start()) > line:
            break
        name = m.group(1)
    return name


def release_tags(repo):
    """{version: tag} for the tags that name a version."""
    tags = {}
    for tag in git(repo, "tag", "-l").decode().split():
        version = tag_version(tag)
        if version and (version not in tags or tag.startswith("v")):
            tags[version] = tag
    return tags


def is_ancestor(repo, older, newer):
    """True when older is an ancestor of (or equal to) newer."""
    older_sha = git(repo, "rev-parse", "--verify", "-q", f"{older}^{{commit}}", check=False).strip()
    base = git(repo, "merge-base", older, newer, check=False).strip()
    return bool(older_sha) and base == older_sha


def tag_for(tags, version):
    """The tag naming version, comparing 3.0 and 3.0.0 as equal, or None."""
    return next((t for v, t in tags.items() if vcmp(v, version) == 0), None)


OVERRIDE_TRAILER = re.compile(r"^Semver-Override:[ \t]*(\S.*)$", re.I | re.M)


def merged_pull_request_labels(sha, token, repository):
    """Labels of the merged pull requests that contain sha, from the API."""
    if not (token and repository and re.fullmatch(r"[\w.-]+/[\w.-]+", repository)):
        return []
    try:
        pulls = api_get(f"{API}/repos/{repository}/commits/{sha}/pulls", token)
    except (urllib.error.URLError, OSError, ValueError):
        return []
    if not isinstance(pulls, list):
        return []
    return [
        str(label.get("name", ""))
        for pull in pulls
        if isinstance(pull, dict) and pull.get("merged_at")
        for label in pull.get("labels") or []
        if isinstance(label, dict)
    ]


def overrides(repo, old, new, section_lines, labels, tag=None, trusted_only=False):
    """Return (applied, ignored) overrides.

    Only a maintainer controls a semver-override label (it needs triage
    access) and the message of an annotated release tag. A commit message,
    including the tagged commit's, and a CHANGELOG line can come from any
    contributor, and a lightweight tag has no message of its own, so with
    trusted_only (blocking mode) those are listed as ignored instead of
    applied."""
    trusted, authored = [], []
    for label in labels:
        if label.lower().startswith("semver-override"):
            trusted.append(f"pull request label {label!r}")
    if tag and git(repo, "cat-file", "-t", f"refs/tags/{tag}", check=False).strip() == b"tag":
        message = git(repo, "for-each-ref", "--format=%(contents)", f"refs/tags/{tag}").decode(errors="replace")
        for m in OVERRIDE_TRAILER.finditer(message):
            trusted.append(f"annotated tag {tag}: Semver-Override: {m.group(1).strip()}")
    log = git(
        repo, "log", "--format=%H%x1f%(trailers:key=Semver-Override,valueonly,separator=%x1e)%x1d", f"{old}..{new}"
    ).decode(errors="replace")
    for record in log.split("\x1d"):
        sha, _, values = record.strip().partition("\x1f")
        for value in filter(None, (v.strip() for v in values.split("\x1e"))):
            authored.append(f"commit {sha[:7]} trailer Semver-Override: {value}")
    for line, text in section_lines:
        m = re.search(r"semver-override:\s*(.+)", text, re.I)
        if m:
            authored.append(f"CHANGELOG line {line}: {m.group(1).strip()}")
    return (trusted, authored) if trusted_only else (trusted + authored, [])


def semver(repo, info_path, head="HEAD", tag=None, base=None, labels=(), trusted_only=False):
    """Return (findings, summary dict)."""
    head_tree = GitTree(repo, head)
    facts = plugin_facts(head_tree, info_path)
    if facts is None or facts["version"] is None:
        return [finding("semver", ERROR, "INFO has no readable version; the bump cannot be checked")], {}
    new = facts["version"]
    root = facts["root"]
    if base is not None:
        base_facts = plugin_facts(GitTree(repo, base), info_path)
        if base_facts and base_facts["version"] == new:
            return [], {"skipped": f"INFO version {vstr(new)} is unchanged"}

    # The baseline is the newest tag below the new version on any branch,
    # so a tag cut elsewhere is not skipped. A higher tag fails the check
    # when this commit descends from it (a downgrade) or when it is on the
    # same or a lower release line. A maintenance branch does not descend
    # from the newer release, so 1.0.1 after 2.0 passes there.
    tags = release_tags(repo)
    if tag:
        tags = {v: t for v, t in tags.items() if t != tag}
    found = []
    released = sorted(tags, key=vkey)
    same = tag_for(tags, new)
    higher = [
        v
        for v in released
        if vcmp(v, new) > 0 and (vkey(v)[:2] <= vkey(new)[:2] or is_ancestor(repo, f"refs/tags/{tags[v]}", head))
    ]
    if same or higher:
        found.append(
            finding(
                "version",
                ERROR,
                f"Version {vstr(new)} is "
                + (f"already released as {same}" if same else f"lower than the released {tags[higher[-1]]}"),
                info_path,
                facts["keys"]["version"][1],
            )
        )
    older = [v for v in released if vcmp(v, new) < 0]
    if not older:
        if released and not (same or higher):
            found.append(
                finding(
                    "version",
                    ERROR,
                    f"Version {vstr(new)} is lower than every release tag ({tags[released[0]]} is the lowest), "
                    "so there is no previous release to compare with",
                    info_path,
                    facts["keys"]["version"][1],
                )
            )
        return found, {"new": vstr(new), "previous": None}
    prev = older[-1]
    prev_tag = tags[prev]
    if not is_ancestor(repo, f"refs/tags/{prev_tag}", head):
        found.append(
            finding(
                "version",
                NOTICE,
                f"The previous release {prev_tag} is not an ancestor of this commit; it is still the baseline",
            )
        )
    actual = bump_level(prev, new)
    gap = version_gap(prev, new)
    if gap:
        found.append(
            finding(
                "version",
                WARNING,
                f"Version {vstr(new)} skips {gap} after {prev_tag}",
                info_path,
                facts["keys"]["version"][1],
            )
        )

    old_tree = GitTree(repo, prev_tag)
    old_facts = plugin_facts(old_tree, info_path) or {"compat": None, "php": None, "floors": []}
    detections = []  # (level, message, file, line)

    history = history_file(head_tree, root)
    section_lines = []
    if history:
        section = changelog_section(head_tree.read(history), new)
        if section:
            section_lines = section[1]
            for line, text in section_lines:
                if re.match(r"^\s*[*-]\s*feature\b", text, re.I):
                    detections.append((MINOR, f"CHANGELOG lists a feature: {text.strip()[:100]}", history, line))

    info_lines = facts["keys"]
    if old_facts["compat"] and facts["compat"] and vcmp(facts["compat"], old_facts["compat"]) > 0:
        detections.append(
            (
                MAJOR,
                f"compat raised from {vstr(old_facts['compat'])} to {vstr(facts['compat'])}",
                info_path,
                info_lines["compat"][1],
            )
        )
    old_php, new_php = effective_floor(old_facts), effective_floor(facts)
    if old_php and new_php and vcmp(new_php, old_php) > 0:
        line = info_lines["php"][1] if "php" in info_lines else None
        detections.append((MAJOR, f"PHP floor raised from {vstr(old_php)} to {vstr(new_php)}", info_path, line))

    for sha, subject, value in info_version_history(repo, prev_tag, head, info_path):
        if vcmp(value, new) > 0 and bump_level(prev, value) > actual:
            detections.append(
                (
                    bump_level(prev, value),
                    f"INFO version was {vstr(value)} at {sha} ({subject}) before this release set "
                    f"{vstr(new)}; a release prepared as {BUMP_NAMES[bump_level(prev, value)]} was renumbered",
                    info_path,
                    info_lines["version"][1],
                )
            )

    old_src, new_src = old_tree.sources(root), head_tree.sources(root)
    detections += structural_changes(repo, prev_tag, head, root, old_tree, head_tree, old_src, new_src)

    required = max([d[0] for d in detections], default=PATCH)
    summary = {"new": vstr(new), "previous": prev_tag, "bump": BUMP_NAMES[actual], "required": BUMP_NAMES[required]}
    if required <= actual:
        found += [finding("semver", NOTICE, d[1], d[2], d[3]) for d in detections if d[0] == PATCH]
        return found, summary
    applied, ignored = overrides(repo, prev_tag, head, section_lines, labels, tag, trusted_only)
    if ignored:
        summary["override_ignored"] = ignored
    severity = NOTICE if applied else ERROR
    if applied:
        summary["override"] = applied
    # An accepted override stays visible: a warning keeps it in the pull
    # request comment and opens the release issue.
    for item in applied:
        found.append(finding("semver", WARNING, f"Semver gate overridden by {item}"))
    for level, message, path, line, *at_base in detections:
        # A location at the previous tag names a file the new commit may not
        # have; "base" keeps it out of the file annotations.
        ref = "base" if at_base and at_base[0] else head
        if level == PATCH:
            found.append(finding("semver", NOTICE, message, path, line))
        elif level > actual:
            found.append(
                finding(
                    "semver",
                    severity,
                    f"{vstr(prev)} to {vstr(new)} is a {BUMP_NAMES[actual]} bump, but this needs a "
                    f"{BUMP_NAMES[level]} one: {message}" + (" (overridden)" if applied else ""),
                    path,
                    line,
                    ref=ref if path else None,
                )
            )
    return found, summary


def version_gap(prev, new):
    p, n = vkey(prev), vkey(new)
    if n[0] > p[0] + 1:
        return f"major version {p[0] + 1}" + (f" to {n[0] - 1}" if n[0] - 1 > p[0] + 1 else "")
    if n[0] == p[0] and n[1] > p[1] + 1:
        return f"{p[0]}.{p[1] + 1}"
    if n[:2] == p[:2] and n[2] > p[2] + 1:
        return f"{p[0]}.{p[1]}.{p[2] + 1}"
    return None


def info_version_history(repo, old, new, info_path):
    """Yield (short sha, subject, version) for each INFO version set between
    two commits."""
    log = git(
        repo, "log", "-p", "--format=%x1d%h%x1f%s", "--no-ext-diff", "--no-textconv", f"{old}..{new}", "--", info_path
    ).decode(errors="replace")
    for record in log.split("\x1d")[1:]:
        header, _, body = record.partition("\n")
        sha, _, subject = header.partition("\x1f")
        for m in re.finditer(r"^\+\s*version\s*=\s*['\"]?([0-9.]+)", body, re.M):
            version = parse_version(m.group(1))
            if version:
                yield sha, subject[:80], version


def structural_changes(repo, old, new, root, old_tree, new_tree, old_src, new_src):
    out = []
    old_tables, old_columns = schema(old_src)
    new_tables, new_columns = schema(new_src)
    for table in sorted(set(new_tables) - set(old_tables)):
        out.append((MINOR, f"adds table {table}", *new_tables[table]))
    for key in sorted(set(new_columns) - set(old_columns)):
        if key[0] not in new_tables or key[0] in old_tables:
            out.append((MINOR, f"adds column {key[0]}.{key[1]}", *new_columns[key]))

    old_realms, new_realms = realms(old_src), realms(new_src)
    for files, display, path, line in old_realms:
        match = [r for r in new_realms if r[0] & files]
        if not match:
            out.append(
                (MAJOR, f"removes realm '{display}' ({', '.join(sorted(files))}) defined at {old}", path, line, True)
            )
        elif all(r[1] != display for r in match):
            # Cacti finds the realm by file, so user permissions survive a
            # new display name; it is reported, not counted.
            out.append(
                (
                    PATCH,
                    f"renames realm '{display}' to '{match[0][1]}'; permissions carry over because "
                    "Cacti matches realms by file",
                    match[0][2],
                    match[0][3],
                )
            )
    for files, display, path, line in new_realms:
        if not any(r[0] & files for r in old_realms):
            out.append((MINOR, f"adds realm '{display}'", path, line))

    old_hooks = collect(old_src, HOOK, (1, 2, 3))
    new_hooks = collect(new_src, HOOK, (1, 2, 3))
    for hook in sorted({k[0] for k in new_hooks} - {k[0] for k in old_hooks}):
        where = next(v for k, v in new_hooks.items() if k[0] == hook)
        out.append((MINOR, f"registers the {hook} hook", *where))

    old_settings = settings_keys(old_tree, root, old_src)
    new_settings = settings_keys(new_tree, root, new_src)
    if old_settings and new_settings:
        for key in sorted(set(new_settings) - set(old_settings)):
            out.append((MINOR, f"adds setting {key}", *new_settings[key]))
        for key in sorted(set(old_settings) - set(new_settings)):
            path, line = old_settings[key]
            out.append((MAJOR, f"removes setting {key} defined at {old}", path, line, True))

    status = git(repo, "diff", "--name-status", "-M", "--no-ext-diff", old, new).decode(errors="replace")
    hook_files = {join(root, k[2]): (k[0], where) for k, where in old_hooks.items()}
    entry_points = cli_entry_points(old_src)
    new_paths = set(new_tree.blobs())
    for row in status.split("\n"):
        parts = row.split("\t")
        if len(parts) < 2:
            continue
        kind, path = parts[0], parts[1]
        if kind.startswith(("D", "R")) and path not in new_paths:
            if path in hook_files:
                hook, (reg_path, reg_line) = hook_files[path]
                out.append(
                    (MAJOR, f"deletes {path}, registered for the {hook} hook at {old}", reg_path, reg_line, True)
                )
            elif path in entry_points:
                out.append((MAJOR, f"deletes {path}, a command line entry point at {old}", path, None, True))
        rel = path[len(root) + 1 :] if root and path.startswith(root + "/") else path
        if TEMPLATE_PATH.search(rel) and not EXCLUDED_DIRS.search(rel):
            if kind.startswith("A"):
                out.append((MINOR, f"adds template {path}", path, None))
            elif kind.startswith(("D", "R")):
                if kind.startswith("R"):
                    out.append((MAJOR, f"renames template {path} to {parts[-1]}", parts[-1], None))
                else:
                    out.append((MAJOR, f"removes template {path} (present at {old})", path, None, True))

    base_corpus = {line.strip() for text in old_src.values() for line in lines_of(text)}
    for path, line, text in added_lines(repo, old, new, sorted(new_src)):
        stripped = text.strip()
        if not breaks_schema(text) or stripped.startswith(("//", "*", "#", "/*")) or stripped in base_corpus:
            continue
        func = enclosing_function(new_src[path], line) or ""
        if "uninstall" in func.lower():
            continue
        # Dropping a table the schema still creates is uninstall or rebuild
        # code, not a removal.
        dropped = re.search(r"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?[`'\"]?(\w+)", text, re.I)
        if dropped and dropped.group(1) in new_tables:
            continue
        out.append((MAJOR, f"upgrade code removes or renames schema: {stripped[:100]}", path, line))
    return out


# ---------------------------------------------------------------------------
# matrix
# ---------------------------------------------------------------------------


def matrix(tree, info_path, releases, fallback_php):
    """The install smoke test entries; an entry with an error cannot run and
    fails with that message."""
    released, latest, note = releases
    facts = plugin_facts(tree, info_path)
    if facts is None:
        raise SystemExit(f"{info_path} does not exist")
    floor = effective_floor(facts)
    if floor is None:
        setup = tree.read(join(facts["root"], "setup.php"))
        guard = guard_floor(setup) if setup else None
        floor = guard[0] if guard else parse_version(fallback_php)
    if floor is None:
        raise SystemExit(f"--fallback-php {fallback_php!r} is not a PHP version like 8.2")
    php = f"{floor[0]}.{floor[1]}"
    entries = []
    compat = facts["compat"]
    if compat is None:
        entries.append({"label": "oldest compat", "cacti_ref": "", "php": php, "error": "INFO has no readable compat"})
    elif vcmp(compat, latest) > 0 and vkey(compat) in {vkey(u) for u in upcoming_releases(latest)}:
        branch = upcoming_branch(compat, latest)
        # Cacti 1.3 (develop) needs a newer PHP than the plugin may state:
        # composer.json requires ^8.3 there, so the branch runs on at least that.
        branch_php = max(floor, CACTI_1_3_MIN_PHP, key=vkey) if vkey(compat) >= vkey((1, 3, 0)) else floor
        entries.append(
            {
                "label": f"upcoming compat {vstr(compat)} ({branch})",
                "cacti_ref": branch,
                "php": f"{branch_php[0]}.{branch_php[1]}",
            }
        )
    elif vcmp(compat, latest) > 0:
        entries.append(
            {
                "label": f"oldest compat {vstr(compat)}",
                "cacti_ref": "",
                "php": php,
                "error": f"INFO compat {vstr(compat)} is beyond the next Cacti release (latest {vstr(latest)})",
            }
        )
    elif vcmp(compat, (1, 2, 0)) < 0:
        entries.append(
            {
                "label": f"oldest compat {vstr(compat)}",
                "cacti_ref": "",
                "php": php,
                "error": f"INFO compat {vstr(compat)} predates Cacti 1.2.0, which has no command line installer; "
                "raise compat to a release the plugin is tested on",
            }
        )
    elif compat != latest:
        ref = f"release/{vstr(compat)}" if compat in released else ""
        entry = {"label": f"oldest compat {vstr(compat)}", "cacti_ref": ref, "php": php}
        if not ref:
            entry["error"] = f"INFO compat {vstr(compat)} names no Cacti release tag"
        entries.append(entry)
    # A compat naming the next release refuses every released Cacti, so its
    # branch is the newest Cacti it can be installed on.
    if compat is None or vcmp(compat, latest) <= 0:
        entries.append({"label": f"latest release {vstr(latest)}", "cacti_ref": f"release/{vstr(latest)}", "php": php})
    for entry in entries:
        entry.setdefault("error", "")
    return entries, note


# ---------------------------------------------------------------------------
# publish
# ---------------------------------------------------------------------------


def code(text):
    """Render text from the plugin repository as a Markdown code span that
    is safe in a table cell. Inside a code span GitHub renders no links,
    images, HTML, autolinks or mentions; the fence is longer than any run of
    backticks in the text, and pipes are escaped so the cell does not split."""
    text = re.sub(r"[\x00-\x1f\x7f]", " ", str(text)).replace("|", "\\|")
    if not text.strip():
        return ""
    fence = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    return f"{fence} {text} {fence}"


def render(report):
    findings = report.get("findings", [])
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in (ERROR, WARNING, NOTICE)}
    mode = report.get("mode", "advisory")
    out = [COMMENT_MARKER, "### Plugin release checks", ""]
    out.append(
        f"{counts[ERROR]} error(s), {counts[WARNING]} warning(s), {counts[NOTICE]} notice(s). "
        f"Mode: {mode}" + (" (errors fail the check)." if mode == "blocking" else " (nothing fails the check).")
    )
    semver_summary = report.get("semver") or {}
    if semver_summary.get("previous"):
        out.append("")
        out.append(
            f"Version {semver_summary['new']} after {code(semver_summary['previous'])}: "
            f"a {semver_summary['bump']} bump; the changes need at least {semver_summary['required']}."
        )
    elif semver_summary.get("skipped"):
        out.append("")
        out.append(f"Semver gate skipped: {code(semver_summary['skipped'])}.")
    for item in semver_summary.get("override", []):
        out.append(f"- Override: {code(item)}")
    for item in semver_summary.get("override_ignored", []):
        out.append(f"- Not applied in blocking mode (use the label or the release tag): {code(item)}")
    if findings:
        out += ["", "| Severity | Check | Where | Finding |", "| --- | --- | --- | --- |"]
        for f in sorted(findings, key=lambda f: ({ERROR: 0, WARNING: 1, NOTICE: 2}[f["severity"]], f["check"])):
            where = f"{f['file']}:{f['line']}" if f.get("file") and f.get("line") else (f.get("file") or "")
            out.append(f"| {f['severity']} | {f['check']} | {code(where)} | {code(f['message'])} |")
    out += [
        "",
        "Overrides: a `semver-override` pull request label, a `Semver-Override: <reason>` commit trailer, "
        "or a `semver-override: <reason>` line in the version's CHANGELOG section. "
        "See docs/plugin-release-checks.md in Cacti/.github.",
    ]
    return "\n".join(out) + "\n"


def annotate(findings, blocking):
    for f in findings:
        level = f["severity"] if blocking else ("warning" if f["severity"] == ERROR else f["severity"])
        location = ""
        if f.get("file") and not f.get("ref", None) == "base":
            # Workflow command properties escape %, CR, LF, ":" and ",".
            path = (
                str(f["file"])
                .replace("%", "%25")
                .replace("\r", "%0D")
                .replace("\n", "%0A")
                .replace(":", "%3A")
                .replace(",", "%2C")
            )
            location = f" file={path}" + (f",line={f['line']}" if f.get("line") else "")
        message = re.sub(r"[\r\n]", " ", f["message"]).replace("%", "%25")
        print(f"::{level}{location}::{message}")


def api_send(method, url, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "cacti-plugin-release-checks",
            "Authorization": f"Bearer {token}",
        },
    )
    if data is not None:
        request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read()
        return json.loads(raw) if raw else None


def api_list(url, token):
    """Every item of a paginated list endpoint, following up to 10 pages."""
    items = []
    for page in range(1, 11):
        batch = api_send("GET", f"{url}{'&' if '?' in url else '?'}per_page=100&page={page}", token)
        if not isinstance(batch, list):
            raise ValueError(f"expected a list from {url}")
        items += batch
        if len(batch) < 100:
            break
    return items


def upsert_comment(repo, number, token, body):
    comments = api_list(f"{API}/repos/{repo}/issues/{number}/comments", token)
    mine = next(
        (
            c
            for c in comments
            if COMMENT_MARKER in (c.get("body") or "") and (c.get("user") or {}).get("login") == "github-actions[bot]"
        ),
        None,
    )
    if mine:
        api_send("PATCH", f"{API}/repos/{repo}/issues/comments/{mine['id']}", token, {"body": body})
    else:
        api_send("POST", f"{API}/repos/{repo}/issues/{number}/comments", token, {"body": body})


def open_issue(repo, tag, token, body):
    title = f"Release checks for {tag}"
    issues = api_list(f"{API}/repos/{repo}/issues?state=open&creator=github-actions%5Bbot%5D", token)
    mine = next((i for i in issues if i.get("title") == title and COMMENT_MARKER in (i.get("body") or "")), None)
    if mine:
        api_send("PATCH", f"{API}/repos/{repo}/issues/{mine['number']}", token, {"body": body})
    else:
        api_send("POST", f"{API}/repos/{repo}/issues", token, {"title": title, "body": body})


def publish(report, env):
    blocking = report.get("mode") == "blocking"
    findings = report.get("findings", [])
    body = render(report)
    summary = env.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write(body)
    annotate(findings, blocking)
    token, repo = env.get("GITHUB_TOKEN"), env.get("GITHUB_REPOSITORY")
    serious = [f for f in findings if f["severity"] in (ERROR, WARNING)]
    try:
        if token and repo and env.get("PR_NUMBER", "").isdigit():
            upsert_comment(repo, env["PR_NUMBER"], token, body)
        elif token and repo and env.get("RELEASE_TAG") and serious:
            open_issue(repo, env["RELEASE_TAG"], token, body)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        # A pull request from a fork gets a read-only token; the summary and
        # annotations above still carry the result.
        print(f"::notice::Could not comment or open an issue ({exc}); see the job summary")
    return 1 if blocking and any(f["severity"] == ERROR for f in findings) else 0


# ---------------------------------------------------------------------------
# Command line
# ---------------------------------------------------------------------------


# Revisions and paths from the command line: a revision may not start with
# "-" (git would read it as an option) or contain "..", which the script
# builds itself; the INFO path stays inside the repository.
REVISION = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/^~@-]*")
REPO_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")


def working_file(path):
    """Resolve a report path inside the working directory, or None."""
    base = os.path.realpath(os.getcwd())
    real = os.path.realpath(path)
    return real if real.startswith(base + os.sep) else None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Release checks for Cacti plugins.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("lint", "semver", "matrix"):
        p = sub.add_parser(name)
        p.add_argument("--plugin", default="plugin", help="plugin repository checkout")
        p.add_argument("--info", default="INFO", help="INFO path inside the repository")
        p.add_argument("--ref", default="HEAD", help="commit to check")
        p.add_argument("--base", help="pull request base commit; checks that need a version change skip without one")
        p.add_argument("--tag", help="release tag being published")
        p.add_argument("--out", help="write the findings to this JSON file")
        if name == "semver":
            p.add_argument("--labels", default="[]", help="JSON list of pull request label names")
            p.add_argument(
                "--trusted-overrides-only",
                action="store_true",
                help="accept only a semver-override label or a trailer in an annotated release tag",
            )
        if name == "matrix":
            p.add_argument("--fallback-php", default="8.2")
    p = sub.add_parser("publish")
    p.add_argument("--report", help="JSON report; default: the base64 REPORT_B64 environment variable")
    p.add_argument("--mode", choices=("advisory", "blocking"), default="advisory")
    args = parser.parse_args(argv)
    token = os.environ.get("GITHUB_TOKEN")

    if args.command == "publish":
        if args.report:
            report_path = working_file(args.report)
            if report_path is None:
                parser.error("--report must be a file inside the working directory")
            with open(report_path, encoding="utf-8") as handle:
                report = json.load(handle)
        elif os.environ.get("REPORT_B64"):
            report = json.loads(base64.b64decode(os.environ["REPORT_B64"]))
        else:
            print("::error::The release checks wrote no report")
            return 1
        report["mode"] = args.mode
        return publish(report, os.environ)

    for option in ("ref", "base", "tag"):
        value = getattr(args, option)
        if value is not None and (not REVISION.fullmatch(value) or ".." in value):
            parser.error(f"--{option} is not a revision name")
    if not REPO_PATH.fullmatch(args.info) or ".." in args.info.split("/"):
        parser.error("--info must be a relative path inside the repository")
    if not os.path.isdir(args.plugin):
        parser.error("--plugin must be a repository directory")
    out_path = None
    if args.out:
        out_path = working_file(args.out)
        if out_path is None:
            parser.error("--out must be a file inside the working directory")
    tree = GitTree(args.plugin, args.ref)
    if args.command == "matrix":
        entries, note = matrix(tree, args.info, cacti_releases(token), args.fallback_php)
        if note:
            print(f"::warning::{note}", file=sys.stderr)
        print(json.dumps(entries))
        return 0
    if args.command == "lint":
        base = GitTree(args.plugin, args.base) if args.base else None
        result = {"findings": lint(tree, args.info, cacti_releases(token), base, args.tag)}
    else:
        labels = json.loads(args.labels) if args.labels else []
        if args.tag and args.trusted_overrides_only:
            # A release has no pull request labels of its own; use the
            # labels of the merged pull request that brought in the commit.
            tagged = git(
                args.plugin, "rev-parse", "--verify", "-q", f"refs/tags/{args.tag}^{{commit}}", check=False
            ).decode()
            if tagged.strip():
                labels += merged_pull_request_labels(tagged.strip(), token, os.environ.get("GITHUB_REPOSITORY"))
        findings, summary = semver(
            args.plugin,
            args.info,
            args.ref,
            args.tag,
            args.base,
            [str(label) for label in labels if label],
            args.trusted_overrides_only,
        )
        result = {"findings": findings, "semver": summary}
    text = json.dumps(result, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
