# +-------------------------------------------------------------------------+
# | Copyright (C) 2004-2026 The Cacti Group                                 |
# |                                                                         |
# | This program is free software; you can redistribute it and/or           |
# | modify it under the terms of the GNU General Public License             |
# | as published by the Free Software Foundation; either version 2          |
# | of the License, or (at your option) any later version.                  |
# +-------------------------------------------------------------------------+
"""Check a plugin pull request against the Cacti core functions it calls.

check    Find calls in the added lines of a diff to core functions that are
         missing, or take a different number or order of arguments, on a
         core branch inside the plugin's INFO compat range. Hits that a
         guard, a wrapper or a plugin definition may explain are marked
         borderline.
judge    Ask the model about the borderline hits only, using
         prompts/core-compat.md. Skips cleanly without an API key.
publish  Write the job summary and annotations, create or update one
         pull request comment, and exit 1 only when blocking is requested
         and a hit stands.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .core_functions import FUNCTIONS, WORK, find_functions, matching_paren, split_top_level, tokenize

COMMENT_MARKER = "<!-- cacti-core-compat -->"

# Names followed by "(" that are language constructs, not function calls.
# fmt: off
NOT_CALLS = {
    "array", "list", "isset", "empty", "unset", "eval", "exit", "die", "echo", "print",
    "include", "include_once", "require", "require_once", "return", "if", "elseif",
    "else", "while", "for", "foreach", "switch", "match", "catch", "declare", "use",
    "function", "fn", "static", "self", "parent", "new", "clone", "instanceof", "and",
    "or", "xor", "yield", "throw", "global", "const", "case", "default", "do", "try",
    "finally", "goto", "namespace", "class", "interface", "trait", "enum", "extends",
    "implements", "abstract", "final", "private", "protected", "public", "readonly", "var",
}
# fmt: on

# Callable-string wrappers: the core function name is a string argument.
WRAPPERS = {"call_user_func", "call_user_func_array", "is_callable", "forward_static_call", "forward_static_call_array"}

PHP_SUFFIXES = (".php", ".inc")


# ---------------------------------------------------------------------------
# INFO and version ranges
# ---------------------------------------------------------------------------


def read_compat(info_text):
    """Return the compat value from an INFO file's [info] section, or None."""
    section = None
    for raw in split_lines(info_text):
        line = raw.strip()
        if not line or line.startswith((";", "#")):
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip().lower()
            continue
        if section == "info" and "=" in line:
            key, _, value = line.partition("=")
            if key.strip().lower() == "compat":
                return value.strip().strip("'\"") or None
    return None


def version_tuple(version):
    return tuple(int(p) for p in re.findall(r"\d+", version))


def compare(a, b):
    ta, tb = version_tuple(a), version_tuple(b)
    width = max(len(ta), len(tb))
    ta += (0,) * (width - len(ta))
    tb += (0,) * (width - len(tb))
    return (ta > tb) - (ta < tb)


def in_range(compat, version):
    """Apply Cacti's plugin_valid_version_range(): space-separated
    constraints, each with an optional <, <=, >, >= or = operator. A bare
    version means >=, which is how 1.2.x reads compat."""
    if not compat:
        return True
    for constraint in compat.split():
        m = re.match(r"^(<=|>=|<|>|=)?([0-9][0-9A-Za-z._-]*)$", constraint)
        if not m:
            raise ValueError(f"compat constraint {constraint!r} is not understood")
        op = m.group(1) or ">="
        result = compare(version, m.group(2))
        ok = {"<": result < 0, "<=": result <= 0, ">": result > 0, ">=": result >= 0, "=": result == 0}[op]
        if not ok:
            return False
    return True


# ---------------------------------------------------------------------------
# Diff parsing and call extraction
# ---------------------------------------------------------------------------


class DiffError(ValueError):
    """The diff cannot be checked safely; the check fails rather than pass."""


def split_lines(text):
    """Split on LF only, as git and PHP count lines, dropping one trailing CR."""
    return [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]


_C_ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


def unquote_path(text):
    """Decode a path git printed in C quotes ("b/na\\303\\257ve.php")."""
    if not (len(text) >= 2 and text[0] == '"' and text[-1] == '"'):
        return text
    out = bytearray()
    body = text[1:-1]
    i = 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out += c.encode("utf-8")
            i += 1
            continue
        nxt = body[i + 1 : i + 2]
        if nxt in _C_ESCAPES:
            out.append(_C_ESCAPES[nxt])
            i += 2
        elif re.fullmatch(r"[0-3][0-7]{2}", body[i + 1 : i + 4]):
            out.append(int(body[i + 1 : i + 4], 8))
            i += 4
        else:
            raise DiffError("malformed quoted path")
    return out.decode("utf-8", errors="replace")


_HUNK = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def binary_names(line):
    """For a "Binary files A and B differ" line, every way to read it as two
    names, since a name may itself contain " and "; otherwise []."""
    prefix, suffix = "Binary files ", " differ"
    if not (line.startswith(prefix) and line.endswith(suffix)):
        return []
    parts = line[len(prefix) : -len(suffix)].split(" and ")
    return [(" and ".join(parts[:k]), " and ".join(parts[k:])) for k in range(1, len(parts))]


def parse_diff(diff_text):
    """Return [(path, [(new_line_number, text, added)])] for each hunk of a PHP file.

    File headers are read only between `diff --git` and the first hunk, and
    each hunk consumes exactly the line counts of its `@@` header, so a body
    line that looks like a header cannot switch files. Raises DiffError for
    a hunk line with an unknown prefix, a malformed hunk header, or a PHP
    file shown as binary (a .gitattributes in the pull request can do that).
    """
    hunks = []
    lines = split_lines(diff_text)
    if lines and lines[-1] == "":
        lines.pop()
    path = None
    in_header = False
    i = 0
    while i < len(lines):
        raw = lines[i]
        i += 1
        if raw.startswith("diff --git "):
            path = None
            in_header = True
        elif in_header and raw.startswith("+++ "):
            # git appends a TAB to a name that contains a space.
            target = raw[4:]
            target = unquote_path(target[:-1] if target.endswith("\t") else target)
            if target == "/dev/null":
                path = None
            elif target.startswith("b/"):
                path = target[2:] if target.endswith(PHP_SUFFIXES) else None
            else:
                raise DiffError("unexpected file header")
        elif in_header and (readings := binary_names(raw)):
            if any(unquote_path(n).endswith(PHP_SUFFIXES) for pair in readings for n in pair):
                raise DiffError("a PHP file is shown as binary; run git diff with --text")
        elif raw.startswith("@@"):
            m = _HUNK.match(raw)
            if not m:
                raise DiffError("malformed hunk header")
            in_header = False
            old_left = int(m.group(1)) if m.group(1) is not None else 1
            new_line = int(m.group(2))
            new_left = int(m.group(3)) if m.group(3) is not None else 1
            hunk = []
            while old_left > 0 or new_left > 0:
                if i >= len(lines):
                    raise DiffError("hunk ends early")
                body = lines[i]
                i += 1
                prefix = body[:1]
                if prefix == " " and old_left > 0 and new_left > 0:
                    hunk.append((new_line, body[1:], False))
                    new_line += 1
                    old_left -= 1
                    new_left -= 1
                elif prefix == "+" and new_left > 0:
                    hunk.append((new_line, body[1:], True))
                    new_line += 1
                    new_left -= 1
                elif prefix == "-" and old_left > 0:
                    old_left -= 1
                elif prefix == "\\":
                    continue
                else:
                    raise DiffError("unexpected line in a hunk")
            while i < len(lines) and lines[i].startswith("\\"):
                i += 1
            if path and hunk:
                hunks.append((path, hunk))
        elif not in_header and raw:
            raise DiffError("unexpected line between hunks")
    return hunks


def count_args(tokens, open_index):
    """Return the argument count of a call, or None when it cannot be known
    from these tokens: the call continues past them, or it spreads an array
    or uses named arguments."""
    close = matching_paren(tokens, open_index)
    if close < 0:
        return None, None
    args = split_top_level(tokens[open_index + 1 : close])
    for arg in args:
        if arg and arg[0].kind == "op" and arg[0].text == "...":
            return None, close
        if len(arg) >= 2 and arg[0].kind == "name" and arg[1].kind == "op" and arg[1].text == ":":
            return None, close
    return len(args), close


def _calls(path, tokens, added, offset):
    calls = []
    for k, t in enumerate(tokens):
        if t.kind != "name" or k + 1 >= len(tokens) or tokens[k + 1].text != "(":
            continue
        line = offset + t.line
        if line not in added:
            continue
        prev = tokens[k - 1] if k else None
        if prev and prev.kind == "op" and prev.text in ("->", "?->", "::"):
            continue
        if prev and prev.kind == "name" and prev.text.lower() in ("function", "fn", "new", "const"):
            continue
        name = t.text.lstrip("\\")
        if "\\" in name or name.lower() in NOT_CALLS:
            continue
        argc, _ = count_args(tokens, k + 1)
        low = name.lower()
        calls.append({"file": path, "line": line, "function": low, "argc": argc, "wrapped": False})
        if low in WRAPPERS and k + 2 < len(tokens) and tokens[k + 2].kind == "str" and tokens[k + 2].text:
            target = tokens[k + 2].text.lstrip("\\").lower()
            if re.fullmatch(r"[a-z_][a-z0-9_]*", target):
                calls.append({"file": path, "line": line, "function": target, "argc": None, "wrapped": True})
    return calls


def extract_calls(path, hunks, source=None):
    """Return the function calls that start on added lines of a file's hunks.

    With the head revision of the file, the whole file is tokenized, so a hunk
    that starts inside a string, a comment or inline HTML is read correctly
    and a call that runs past the hunk is counted. Without it, or when it does
    not match the diff, each hunk is tokenized on its own as PHP.
    """
    added = {number: text for hunk in hunks for number, text, is_added in hunk if is_added}
    if source is not None:
        lines = split_lines(source)
        if all(0 < n <= len(lines) and lines[n - 1] == text for n, text in added.items()):
            return _calls(path, tokenize(source), added, 0)
    calls = []
    for hunk in hunks:
        tokens = tokenize("\n".join(text for _, text, _ in hunk), php_mode=True)
        calls += _calls(path, tokens, added, hunk[0][0] - 1)
    return calls


# ---------------------------------------------------------------------------
# Plugin context
# ---------------------------------------------------------------------------


def read_plugin_file(plugin_dir, rel):
    """Return the text of a regular file inside the plugin checkout, or None.

    Symbolic links are refused: their target could be any file on the runner,
    and its text would reach the model and the comment.
    """
    root = Path(plugin_dir).resolve()
    path = root / rel
    try:
        if (
            any(p.is_symlink() for p in [path, *path.parents] if p != root and root in p.parents)
            or not path.is_file()
            or root not in path.resolve().parents
        ):
            return None
        # Bytes, not text mode: universal newlines would turn a lone CR into
        # a line break that git and PHP do not see.
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None


def plugin_context(plugin_dir):
    """Return (functions the plugin defines, {file: names it guards with function_exists})."""
    defined = {}
    guards = {}
    root = Path(plugin_dir)
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root).as_posix()
        if not rel.endswith(PHP_SUFFIXES) or rel.startswith((".git/", "vendor/")):
            continue
        source = read_plugin_file(plugin_dir, rel)
        if source is None:
            continue
        for name in find_functions(source):
            defined.setdefault(name, rel)
        names = set()
        tokens = tokenize(source)
        for k, t in enumerate(tokens):
            if (
                t.kind == "name"
                and t.text.lower() in ("function_exists", "is_callable")
                and k + 2 < len(tokens)
                and tokens[k + 1].text == "("
                and tokens[k + 2].kind == "str"
                and tokens[k + 2].text
            ):
                names.add(tokens[k + 2].text.lstrip("\\").lower())
        if names:
            guards[rel] = names
    return defined, guards


def context_lines(plugin_dir, path, line, radius=6):
    source = read_plugin_file(plugin_dir, path)
    if source is None:
        return ""
    lines = split_lines(source)
    start = max(0, line - 1 - radius)
    end = min(len(lines), line + radius)
    return "\n".join(f"{n + 1}: {lines[n]}" for n in range(start, end))


# ---------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------


def signature(entry):
    return ", ".join(
        ("&" if p["by_ref"] else "")
        + ("..." if p["variadic"] else "")
        + p["name"]
        + (" = ..." if p["optional"] else "")
        for p in entry["params"]
    )


def safe_path(path):
    """A path from the pull request, made safe for Markdown: only plain
    path characters survive, so it cannot end a code span or a table cell,
    mention anyone or embed a link."""
    return re.sub(r"[^A-Za-z0-9_./ -]", "?", path)


def moved_parameter(entries, argc):
    """Return (name, {branch: index}) for a parameter that sits at different
    positions on different branches, at a position the call reaches, or None.

    Comparing names position by position would report every rename; a moved
    name is what changes the meaning of a positional argument, as $timeout
    does in cacti_exec() between release/1.2.31 and 1.2.x."""
    positions = {}
    for branch, entry in entries:
        for index, param in enumerate(entry["params"]):
            positions.setdefault(param["name"], {})[branch] = index
    for name, where in positions.items():
        indexes = set(where.values())
        if len(where) > 1 and len(indexes) > 1 and (argc is None or min(indexes) < argc):
            return name, where
    return None


def core_api(ref):
    """Functions a plugin can call: those in lib/ and include/. Functions in
    core's root page scripts exist only while that page runs."""
    return {
        name: entry
        for name, entry in ref["functions"].items()
        if entry.get("file", "lib/").startswith(("lib/", "include/"))
    }


def check(core, compat, diff_text, plugin_dir):
    refs = core["refs"]
    api = {name: core_api(ref) for name, ref in refs.items()}
    notes = []
    versioned = [name for name, ref in refs.items() if ref.get("version")]
    if not compat:
        notes.append("The plugin INFO file has no compat value, so every core branch is checked.")
        branches = versioned
    else:
        try:
            branches = [name for name in versioned if in_range(compat, refs[name]["version"])]
        except ValueError:
            notes.append("The plugin INFO compat value could not be read, so every core branch is checked.")
            branches = versioned
    known = set()
    for functions in api.values():
        known.update(functions)
    defined, guards = plugin_context(plugin_dir)

    files = {}
    for path, hunk in parse_diff(diff_text):
        files.setdefault(path, []).append(hunk)

    hits = []
    seen = set()
    for path, hunks in files.items():
        for call in extract_calls(path, hunks, read_plugin_file(plugin_dir, path)):
            name = call["function"]
            if name not in known:
                continue  # a PHP built-in, or a plugin or library function

            problems = []
            missing = [b for b in branches if name not in api[b]]
            if missing:
                problems.append(
                    (
                        "undefined",
                        missing,
                        f"`{name}()` is not defined in Cacti core on " + ", ".join(f"`{b}`" for b in missing),
                    )
                )
            present = [b for b in branches if name in api[b]]
            argc = call["argc"]
            bad = []
            if argc is not None:
                for b in present:
                    entry = api[b][name]
                    if argc < entry["min_args"] or (entry["max_args"] is not None and argc > entry["max_args"]):
                        bad.append(b)
                if bad:
                    problems.append(
                        (
                            "arity",
                            bad,
                            f"`{name}()` is called with {argc} argument(s); "
                            + "; ".join(f"`{b}` takes ({signature(api[b][name])})" for b in bad),
                        )
                    )
            moved = None if bad else moved_parameter([(b, api[b][name]) for b in present], argc)
            if moved:
                param, where = moved
                places = ", ".join(f"{i + 1} on `{b}`" for b, i in where.items())
                count = "an unknown number of" if argc is None else str(argc)
                problems.append(
                    (
                        "signature",
                        sorted(where, key=present.index),
                        f"`{param}` of `{name}()` is parameter {places}, and the call passes {count} argument(s)",
                    )
                )

            for kind, affected, detail in problems:
                key = (path, call["line"], name, kind)
                if key in seen:
                    continue
                seen.add(key)
                reasons = []
                if name in defined:
                    reasons.append(f"the plugin defines `{name}()` in `{safe_path(defined[name])}`")
                if name in guards.get(path, set()):
                    reasons.append(f"the file checks `function_exists('{name}')` or `is_callable('{name}')`")
                if any(api[b].get(name, {}).get("guarded") for b in api):
                    reasons.append(f"core defines `{name}()` behind a `function_exists()` guard")
                if call["wrapped"]:
                    reasons.append("called through a callable string")
                if kind == "signature" and argc is None:
                    reasons.append("the argument count is not visible in the diff")
                hits.append(
                    {
                        "id": f"H{len(hits) + 1}",
                        "file": path,
                        "line": call["line"],
                        "function": name,
                        "kind": kind,
                        "branches": affected,
                        "detail": detail,
                        "borderline": bool(reasons),
                        "reasons": reasons,
                        "verdict": None,
                        "verdict_reason": None,
                    }
                )

    return {
        "compat": compat,
        "branches_in_range": branches,
        "refs": {name: {"commit": ref.get("commit"), "version": ref.get("version")} for name, ref in refs.items()},
        "hits": hits,
        "notes": notes,
        "judged": False,
        "judge_note": None,
    }


# ---------------------------------------------------------------------------
# judge
# ---------------------------------------------------------------------------

VERDICTS = {"compatible", "incompatible", "unsure"}


def fence(tag, text):
    # The closing tag cannot appear inside the block, so input cannot end the fence early.
    escaped = text.replace(f"</{tag}", "<\\/" + tag)
    return f"<{tag}>\n{escaped}\n</{tag}>"


def build_judge_message(report, plugin_dir, diff_text, info_text):
    items = []
    for hit in report["hits"]:
        if not hit["borderline"]:
            continue
        items.append(
            {
                "id": hit["id"],
                "file": hit["file"],
                "line": hit["line"],
                "function": hit["function"],
                "kind": hit["kind"],
                "branches": hit["branches"],
                "detail": hit["detail"],
                "why_borderline": hit["reasons"],
                "context": context_lines(plugin_dir, hit["file"], hit["line"]),
            }
        )
    return "\n\n".join(
        [
            "Core branches inside the plugin's compat range: " + ", ".join(report["branches_in_range"]),
            fence("untrusted_plugin_info", info_text[:4000]),
            fence("untrusted_hits", json.dumps(items, indent=1)),
            fence("untrusted_diff", diff_text[:60000]),
        ]
    )


def call_model(api_key, model, system_prompt, message, timeout=300):
    payload = json.dumps(
        {
            "model": model,
            "max_tokens": 16000,
            "system": system_prompt,
            "messages": [{"role": "user", "content": message}],
        }
    ).encode()
    request = urllib.request.Request(
        "https://api.anthropic.com/v1/messages",
        data=payload,
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read())
    if not isinstance(body, dict) or not isinstance(body.get("content"), list):
        raise ValueError("unexpected API response")
    if body.get("stop_reason") == "refusal":
        raise RuntimeError("the model declined the request")
    return "".join(str(b.get("text", "")) for b in body["content"] if isinstance(b, dict) and b.get("type") == "text")


def redact(text):
    """Remove secret values from text that reaches the comment or summary:
    the API key, the token, and any other secret-looking environment value."""
    for name, value in os.environ.items():
        if len(value) >= 8 and (
            name in ("ANTHROPIC_API_KEY", "GITHUB_TOKEN") or re.search(r"KEY|TOKEN|SECRET|PASSWORD", name)
        ):
            text = text.replace(value, "[redacted]")
    return text


def clean_reason(text):
    """Model text is shown in a public comment: one plain line, no links,
    images, HTML or mentions."""
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", str(text))
    text = re.sub(r"<[^>]*>", "", text)
    text = re.sub(r"(?i)\b(?:https?://|www\.)\S+", "", text)
    text = text.replace("@", "@\u200b").replace("`", "'")
    text = " ".join(redact(text).split())
    return text[:300]


def parse_verdicts(text, ids):
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("no JSON object in the model reply")
    data = json.loads(m.group(0))
    items = data.get("verdicts") if isinstance(data, dict) else None
    if not isinstance(items, list):
        raise ValueError("the model reply has no verdicts list")
    verdicts = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        hit_id, verdict = item.get("id"), item.get("verdict")
        if hit_id in ids and verdict in VERDICTS:
            verdicts[hit_id] = (verdict, clean_reason(item.get("reason", "")))
    return verdicts


def judge(report, plugin_dir, diff_text, info_text, prompt_text, api_key, model):
    borderline = [h for h in report["hits"] if h["borderline"]]
    if not borderline:
        report["judge_note"] = None
        return report
    if not api_key:
        report["judge_note"] = (
            "No model API key is available to this run, so borderline hits are listed without a verdict."
        )
        return report
    try:
        reply = call_model(api_key, model, prompt_text, build_judge_message(report, plugin_dir, diff_text, info_text))
        verdicts = parse_verdicts(reply, {h["id"] for h in borderline})
    except (urllib.error.URLError, OSError, ValueError, RuntimeError, TypeError, AttributeError) as exc:
        print(f"::warning::core-compat model review skipped: {exc}", file=sys.stderr)
        report["judge_note"] = "The model review did not complete, so borderline hits are listed without a verdict."
        return report
    for hit in borderline:
        if hit["id"] in verdicts:
            hit["verdict"], hit["verdict_reason"] = verdicts[hit["id"]]
    report["judged"] = True
    return report


# ---------------------------------------------------------------------------
# publish
# ---------------------------------------------------------------------------


def confirmed(hit):
    """A hit the check settled by itself, or the model confirmed."""
    return not hit["borderline"] or hit["verdict"] == "incompatible"


def stands(hit):
    """A hit that counts when the check is blocking: every hit except a
    borderline one the model judged compatible. Unjudged and unsure hits
    count, so a guard elsewhere in the file, or a fork pull request that gets
    no API key, cannot clear a hit by itself."""
    return not (hit["borderline"] and hit["verdict"] == "compatible")


def render(report):
    lines = [COMMENT_MARKER, "## Core compatibility", ""]
    compat = safe_path(report["compat"]) if report["compat"] else "(none)"
    refs = ", ".join(f"`{name}` ({ref['version']})" for name, ref in report["refs"].items())
    lines.append(
        f"Plugin compat: `{compat}`. Core branches checked: {refs}. "
        f"In range: {', '.join(f'`{b}`' for b in report['branches_in_range']) or 'none'}."
    )
    for note in report.get("notes", []):
        lines += ["", note]
    lines.append("")
    hits = report["hits"]
    if not hits:
        lines.append(
            "No changed line calls a core function that is missing or has a different signature on a branch in range."
        )
    else:
        lines.append("| | Location | Finding | Notes |")
        lines.append("| --- | --- | --- | --- |")
        for hit in hits:
            if not hit["borderline"]:
                mark, notes = "**hit**", ""
            else:
                verdict = hit["verdict"] or "not judged"
                mark = "**hit**" if verdict == "incompatible" else verdict
                notes = "; ".join(hit["reasons"])
                if hit["verdict_reason"]:
                    notes += f". Model: {hit['verdict_reason']}"
            detail = hit["detail"].replace("|", "\\|")
            lines.append(
                f"| {mark} | `{safe_path(hit['file'])}:{hit['line']}` | {detail} | {notes.replace('|', '/')} |"
            )
    if report.get("judge_note"):
        lines += ["", report["judge_note"]]
    lines += [
        "",
        "Advisory check from the shared `core-compat.yml` workflow. When the caller makes it blocking, "
        "every hit counts except those the model judged compatible.",
    ]
    return "\n".join(lines) + "\n"


def github_request(method, url, token, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read() or b"null")


def upsert_comment(repo, pr_number, token, body, has_hits):
    base = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
    existing = None
    page = 1
    while existing is None:
        batch = github_request("GET", f"{base}?per_page=100&page={page}", token)
        if not batch:
            break
        existing = next(
            (
                c
                for c in batch
                if COMMENT_MARKER in (c.get("body") or "")
                and (c.get("user") or {}).get("login") == "github-actions[bot]"
            ),
            None,
        )
        page += 1
    if existing:
        github_request("PATCH", existing["url"], token, {"body": body})
    elif has_hits:
        github_request("POST", base, token, {"body": body})


def annotation_text(text):
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def annotation_property(text):
    return annotation_text(text).replace(":", "%3A").replace(",", "%2C")


def publish(report, blocking, repo, pr_number, token, summary_path):
    body = redact(render(report))
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(body.replace(COMMENT_MARKER + "\n", ""))
    for hit in report["hits"]:
        level = "warning" if confirmed(hit) else "notice"
        print(
            f"::{level} file={annotation_property(hit['file'])},line={hit['line']}::"
            f"{annotation_text(hit['detail'].replace('`', ''))}"
        )
    if token and repo and pr_number:
        try:
            upsert_comment(repo, pr_number, token, body, bool(report["hits"]))
        except (urllib.error.URLError, OSError) as exc:
            # A fork pull request gets a read-only token; the summary still has the result.
            print(f"::warning::could not post the core-compat comment: {exc}", file=sys.stderr)
    standing = [h for h in report["hits"] if stands(h)]
    if blocking and standing:
        print(f"::error::{len(standing)} core compatibility hit(s) stand", file=sys.stderr)
        return 1
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

# Fixed layout under the working directory, as the workflow lays it out: the
# plugin checkout in plugin/, work files in core-compat/. No file path comes
# from the command line; INFO's path inside the plugin comes from
# PLUGIN_INFO and is read through read_plugin_file.
PLUGIN = Path("plugin")
DIFF = WORK / "pr.diff"
REPORT = WORK / "report.json"
PROMPT = Path(__file__).resolve().parent.parent / "prompts" / "core-compat.md"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check a plugin pull request against the Cacti core functions it calls. Reads plugin/ and "
        "core-compat/ under the working directory."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    sub.add_parser("judge")
    p = sub.add_parser("publish")
    p.add_argument("--blocking", choices=("true", "false"), default="false")
    args = parser.parse_args(argv)

    if args.command == "check":
        info_text = read_plugin_file(PLUGIN, os.environ.get("PLUGIN_INFO", "INFO")) or ""
        core = json.loads(FUNCTIONS.read_text(encoding="utf-8"))
        diff_text = DIFF.read_bytes().decode("utf-8", errors="replace")
        try:
            report = check(core, read_compat(info_text), diff_text, PLUGIN)
        except DiffError as exc:
            print(f"::error::core-compat cannot check this diff: {exc}", file=sys.stderr)
            return 1
        REPORT.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        print(
            f"{len(report['hits'])} hit(s), {sum(h['borderline'] for h in report['hits'])} borderline; "
            f"compat {report['compat']!r}, in range: {', '.join(report['branches_in_range'])}"
        )
        return 0

    if not REPORT.is_file():
        # The check step failed and already shows why; there is nothing to add.
        print("::warning::no core-compat report to process", file=sys.stderr)
        return 0
    report = json.loads(REPORT.read_text(encoding="utf-8"))

    if args.command == "judge":
        info_text = read_plugin_file(PLUGIN, os.environ.get("PLUGIN_INFO", "INFO")) or ""
        report = judge(
            report,
            PLUGIN,
            DIFF.read_bytes().decode("utf-8", errors="replace"),
            info_text,
            PROMPT.read_text(encoding="utf-8"),
            os.environ.get("ANTHROPIC_API_KEY", ""),
            os.environ.get("CORE_COMPAT_MODEL", "claude-opus-5-5"),
        )
        REPORT.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
        return 0

    return publish(
        report,
        args.blocking == "true",
        os.environ.get("GITHUB_REPOSITORY", ""),
        os.environ.get("PR_NUMBER", ""),
        os.environ.get("GITHUB_TOKEN", ""),
        os.environ.get("GITHUB_STEP_SUMMARY", ""),
    )


if __name__ == "__main__":
    sys.exit(main())
