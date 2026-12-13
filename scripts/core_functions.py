# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""List the global functions Cacti core defines on each supported branch.

Fetches each ref of Cacti/cacti shallowly with a sparse checkout of lib/,
include/ and the root files, parses every PHP file for global function
definitions and writes one JSON document:

    {"refs": {"develop": {"commit": ..., "version": ..., "functions": {
        "name": {"file": ..., "params": [...], "min_args": n,
                 "max_args": n or null, "guarded": bool}}}}}

Class methods, closures and namespaced functions are skipped. Third-party
code under include/vendor/ and include/js/ is skipped too: it is not Cacti's
API, and on develop the same libraries come from Composer instead.

A function defined inside `if (!function_exists('name'))` is marked
`guarded`, because another file (or PHP itself) may provide it on a branch
where Cacti does not.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

DEFAULT_REPO = "https://github.com/Cacti/cacti.git"

# name -> ref to fetch, and the commit the ref must resolve to (None = any).
# release/1.2.31 is pinned to the shipped tag commit; the release branch of
# the same name moved past it.
DEFAULT_REFS = {
    "release/1.2.31": ("refs/tags/release/1.2.31", "1e8eaca26b84b128c39ce8cc8ece42d7ff76aac1"),
    "1.2.x": ("refs/heads/1.2.x", None),
    "develop": ("refs/heads/develop", None),
}

SKIP_PREFIXES = ("include/vendor/", "include/js/")

CLASS_KEYWORDS = {"class", "interface", "trait", "enum"}


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------


class Token:
    __slots__ = ("kind", "text", "line")

    def __init__(self, kind, text, line):
        self.kind = kind  # name, var, str, num, op
        self.text = text  # for str: the literal's value when it is constant
        self.line = line

    def __repr__(self):
        return f"Token({self.kind!r}, {self.text!r}, {self.line})"


_NAME = re.compile(r"\\?[A-Za-z_\x80-\xff][A-Za-z0-9_\x80-\xff]*(?:\\[A-Za-z_\x80-\xff][A-Za-z0-9_\x80-\xff]*)*")
_VAR = re.compile(r"\$+[A-Za-z_\x80-\xff][A-Za-z0-9_\x80-\xff]*")
_NUM = re.compile(r"0[xXbBoO][0-9A-Fa-f_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?|\.\d+")
_HEREDOC = re.compile(r"<<<[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1\r?\n")
_OPS = ("...", "?->", "->", "::", "=>", "==", "!=", "<=", ">=", "&&", "||", "??", "++", "--")


def tokenize(source, php_mode=False):
    """Return the code tokens of a PHP source, without comments or whitespace.

    Starts in inline HTML unless php_mode is set. String literals become one
    `str` token; its text is the value for single-quoted strings and for
    double-quoted strings without interpolation, else None.
    """
    tokens = []
    i = 0
    n = len(source)
    line = 1
    in_php = php_mode

    while i < n:
        if not in_php:
            start = source.find("<?", i)
            if start < 0:
                break
            line += source.count("\n", i, start)
            if source.startswith("<?php", start):
                i = start + 5
            elif source.startswith("<?=", start):
                i = start + 3
            else:
                i = start + 2
            in_php = True
            continue

        c = source[i]

        if c == "\n":
            line += 1
            i += 1
        elif c in " \t\r\f\v":
            i += 1
        elif source.startswith("?>", i):
            in_php = False
            tokens.append(Token("op", ";", line))
            i += 2
        elif source.startswith("//", i) or (c == "#" and not source.startswith("#[", i)):
            end = i
            # PHP ends a one-line comment at CR as well as LF.
            while end < n and source[end] not in "\r\n" and not source.startswith("?>", end):
                end += 1
            i = end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            end = n if end < 0 else end + 2
            line += source.count("\n", i, end)
            i = end
        elif c == "'":
            j = i + 1
            buf = []
            while j < n and source[j] != "'":
                if source[j] == "\\" and j + 1 < n and source[j + 1] in "'\\":
                    buf.append(source[j + 1])
                    j += 2
                else:
                    buf.append(source[j])
                    j += 1
            text = "".join(buf)
            tokens.append(Token("str", text, line))
            line += text.count("\n")
            i = j + 1
        elif c == '"' or c == "`":
            j = i + 1
            dynamic = False
            while j < n and source[j] != c:
                if source[j] == "\\":
                    j += 2
                    continue
                if source[j] == "$" or source.startswith("{$", j):
                    dynamic = True
                j += 1
            raw = source[i + 1 : j]
            tokens.append(Token("str", None if dynamic or "\\" in raw else raw, line))
            line += raw.count("\n")
            i = j + 1
        elif c == "<" and (m := _HEREDOC.match(source, i)):
            label = m.group(2)
            close = re.compile(r"^[ \t]*" + re.escape(label) + r"\b", re.M)
            end_m = close.search(source, m.end())
            end = n if end_m is None else end_m.end()
            tokens.append(Token("str", None, line))
            line += source.count("\n", i, end)
            i = end
        elif c == "$" and (m := _VAR.match(source, i)):
            tokens.append(Token("var", m.group(0), line))
            i = m.end()
        elif m := _NAME.match(source, i):
            tokens.append(Token("name", m.group(0), line))
            i = m.end()
        elif (c.isdigit() or c == ".") and (m := _NUM.match(source, i)):
            tokens.append(Token("num", m.group(0), line))
            i = m.end()
        else:
            for op in _OPS:
                if source.startswith(op, i):
                    tokens.append(Token("op", op, line))
                    i += len(op)
                    break
            else:
                tokens.append(Token("op", c, line))
                i += 1

    return tokens


def matching_paren(tokens, open_index):
    """Return the index of the bracket that closes tokens[open_index], or -1."""
    pairs = {"(": ")", "[": "]", "{": "}"}
    stack = []
    for k in range(open_index, len(tokens)):
        t = tokens[k]
        if t.kind != "op":
            continue
        if t.text in pairs:
            stack.append(pairs[t.text])
        elif t.text in (")", "]", "}"):
            if not stack or stack.pop() != t.text:
                return -1
            if not stack:
                return k
    return -1


def split_top_level(tokens):
    """Split a token list on commas outside nested brackets."""
    parts = [[]]
    depth = 0
    for t in tokens:
        if t.kind == "op" and t.text in "([{":
            depth += 1
        elif t.kind == "op" and t.text in ")]}":
            depth -= 1
        if depth == 0 and t.kind == "op" and t.text == ",":
            parts.append([])
        else:
            parts[-1].append(t)
    if parts and not parts[-1]:
        parts.pop()  # trailing comma, or an empty list
    return parts


def parse_params(tokens):
    """Describe a parameter list given the tokens between its parentheses."""
    params = []
    for part in split_top_level(tokens):
        var = next((t.text for t in part if t.kind == "var"), None)
        if var is None:
            continue
        depth = 0
        optional = False
        for t in part:
            if t.kind == "op" and t.text in "([{":
                depth += 1
            elif t.kind == "op" and t.text in ")]}":
                depth -= 1
            elif depth == 0 and t.kind == "op" and t.text == "=":
                optional = True
                break
        variadic = any(t.kind == "op" and t.text == "..." for t in part)
        by_ref = False
        for t in part:
            if t.kind == "var":
                break
            if t.kind == "op" and t.text == "&":
                by_ref = True
        params.append({"name": var, "optional": optional, "variadic": variadic, "by_ref": by_ref})
    return params


def arg_bounds(params):
    """Return (min_args, max_args) for a parameter list; max is None if variadic."""
    min_args = 0
    for index, p in enumerate(params):
        if not p["optional"] and not p["variadic"]:
            min_args = index + 1
    if any(p["variadic"] for p in params):
        return min_args, None
    return min_args, len(params)


def find_functions(source):
    """Return {name: {"params", "min_args", "max_args", "guarded", "line"}}.

    Only global functions: definitions inside a class, interface, trait or
    enum body, closures, arrow functions and namespaced functions are skipped.
    """
    tokens = tokenize(source)
    found = {}
    scopes = []  # one label per open brace: "class", "guard:<name>" or ""
    pending_class = False
    pending_guard = None
    namespaced = False
    k = 0

    while k < len(tokens):
        t = tokens[k]
        prev = tokens[k - 1] if k else None

        if t.kind == "name":
            low = t.text.lower()
            if low in CLASS_KEYWORDS and not (prev and prev.kind == "op" and prev.text in ("::", "->", "?->")):
                nxt = tokens[k + 1] if k + 1 < len(tokens) else None
                # `enum` is only a keyword when a name follows it.
                if low != "enum" or (nxt and nxt.kind == "name"):
                    pending_class = True
            elif low == "namespace" and k + 1 < len(tokens) and tokens[k + 1].kind == "name":
                namespaced = True
            elif (
                low == "function_exists"
                and k + 3 < len(tokens)
                and tokens[k + 1].text == "("
                and tokens[k + 2].kind == "str"
                and tokens[k + 3].text == ")"
            ):
                if tokens[k + 2].text:
                    pending_guard = tokens[k + 2].text.lower()
            elif low == "function" and not (prev and prev.kind == "name" and prev.text.lower() == "use"):
                j = k + 1
                if j < len(tokens) and tokens[j].text == "&":
                    j += 1
                if j + 1 < len(tokens) and tokens[j].kind == "name" and tokens[j + 1].text == "(":
                    name_token = tokens[j]
                    close = matching_paren(tokens, j + 1)
                    in_class = "class" in scopes
                    if close > 0 and not in_class and not namespaced and "\\" not in name_token.text:
                        params = parse_params(tokens[j + 2 : close])
                        min_args, max_args = arg_bounds(params)
                        name = name_token.text.lower()
                        guard = f"guard:{name}"
                        found.setdefault(
                            name,
                            {
                                "params": params,
                                "min_args": min_args,
                                "max_args": max_args,
                                "guarded": guard in scopes,
                                "line": name_token.line,
                            },
                        )
                    if close > 0:
                        k = close
        elif t.kind == "op":
            if t.text == "{":
                if pending_class:
                    scopes.append("class")
                elif pending_guard:
                    scopes.append(f"guard:{pending_guard}")
                else:
                    scopes.append("")
                pending_class = False
                pending_guard = None
            elif t.text == "}":
                if scopes:
                    scopes.pop()
            elif t.text == ";":
                pending_guard = None
                pending_class = False
        k += 1

    return found


# ---------------------------------------------------------------------------
# Fetching and generation
# ---------------------------------------------------------------------------

# Fixed layout under the working directory, as the workflow lays it out. The
# scripts take no file paths on the command line.
WORK = Path("core-compat")
FUNCTIONS = WORK / "core-functions.json"


def git(*args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def fetch_ref(repo, ref, expected_commit, dest):
    """Shallow, sparse fetch of one ref into dest; return the commit SHA."""
    dest.mkdir(parents=True, exist_ok=True)
    git("init", "--quiet", cwd=dest)
    git("remote", "add", "origin", repo, cwd=dest)
    # Cone mode always includes the files at the root of the tree.
    git("sparse-checkout", "set", "--cone", "lib", "include", cwd=dest)
    git(
        "-c",
        "protocol.version=2",
        "fetch",
        "--quiet",
        "--no-tags",
        "--depth",
        "1",
        "--filter=blob:none",
        "origin",
        ref,
        cwd=dest,
    )
    git("-c", "advice.detachedHead=false", "checkout", "--quiet", "FETCH_HEAD", cwd=dest)
    commit = git("rev-parse", "HEAD", cwd=dest)
    if expected_commit and commit != expected_commit:
        raise SystemExit(f"{ref} resolves to {commit}, expected {expected_commit}")
    return commit


def php_files(root):
    for path in sorted(root.rglob("*.php")):
        rel = path.relative_to(root).as_posix()
        if rel.startswith(".git/") or rel.startswith(SKIP_PREFIXES):
            continue
        if "/" in rel and not rel.startswith(("lib/", "include/")):
            continue
        yield rel, path


def core_version(root):
    """Return the numeric part of include/cacti_version, e.g. 1.3.0 for 1.3.0.-1."""
    try:
        text = (root / "include" / "cacti_version").read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    m = re.match(r"\d+(?:\.\d+)*", text)
    return m.group(0) if m else None


def scan_tree(root):
    functions = {}
    for rel, path in php_files(root):
        source = path.read_bytes().decode("utf-8", errors="replace")
        for name, info in find_functions(source).items():
            entry = {"file": rel, **info}
            existing = functions.get(name)
            if existing is None:
                functions[name] = entry
            elif entry["guarded"] and not existing["guarded"]:
                continue
            elif existing["guarded"] and not entry["guarded"]:
                functions[name] = entry
    return dict(sorted(functions.items()))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="List the global functions Cacti core defines on each supported branch, "
        "in core-compat/core-functions.json under the working directory."
    )
    parser.add_argument("--repo", default=DEFAULT_REPO, help="Cacti/cacti clone URL")
    args = parser.parse_args(argv)

    refs = {}
    for name, (ref, expected) in DEFAULT_REFS.items():
        root = WORK / "core" / re.sub(r"[^A-Za-z0-9._-]", "-", name)
        commit = fetch_ref(args.repo, ref, expected, root)
        refs[name] = {"commit": commit, "version": core_version(root), "functions": scan_tree(root)}
        print(f"{name}: {commit}, Cacti {refs[name]['version']}, {len(refs[name]['functions'])} functions")

    FUNCTIONS.write_text(json.dumps({"refs": refs}, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
