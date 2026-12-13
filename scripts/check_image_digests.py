"""Report container image digests that no longer match their tags.

Dependabot updates actions and lockfiles but not an image pinned as
name:tag@sha256:digest inside a workflow run: script, a services: block or a
document. This script finds every such reference in .github/workflows,
actions/*/action.yml and docs/*.md, asks each registry anonymously which
digest the tag points to now, and writes a JSON and a Markdown report of the
references whose pinned digest differs.

Usage: check_image_digests.py [--root DIR] [--json FILE] [--markdown FILE]

It exits 0 when it could check every image, whether or not some are stale,
and 1 when a registry lookup failed; the reports cover both cases.

Copyright (C) 2004-2026 The Cacti Group. GPL-2.0-or-later.
"""

from __future__ import annotations

import argparse
import http.client
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, cast

# The reference form of Cacti/cacti's tests/tools/test_ci_image_digests.py,
# [registry/][namespace/]name:tag@sha256:digest, plus a registry port.
REFERENCE = re.compile(
    r'(?P<repo>(?:[A-Za-z0-9.-]+:[0-9]+/)?[A-Za-z0-9][A-Za-z0-9._/-]*)'
    r':(?P<tag>[A-Za-z0-9._-]+)@sha256:(?P<digest>[0-9a-f]{64})'
)

SOURCES = ('.github/workflows/*.yml', '.github/workflows/*.yaml', 'actions/*/action.yml', 'docs/*.md')

# A multi-platform tag resolves to an index; a single-platform tag to a manifest.
ACCEPT = ', '.join(
    (
        'application/vnd.oci.image.index.v1+json',
        'application/vnd.docker.distribution.manifest.list.v2+json',
        'application/vnd.oci.image.manifest.v1+json',
        'application/vnd.docker.distribution.manifest.v2+json',
    )
)

DIGEST = re.compile(r'^sha256:[0-9a-f]{64}$')
TIMEOUT = 15


@dataclass
class Reference:
    """One pinned image reference and where it appears."""

    repo: str
    tag: str
    digest: str
    where: list[str] = field(default_factory=list)

    @property
    def image(self) -> str:
        return f'{self.repo}:{self.tag}'


def find_references(root: Path) -> list[Reference]:
    """Collects tag@digest references, merging repeats of the same pin."""
    found: dict[tuple[str, str, str], Reference] = {}
    for pattern in SOURCES:
        for path in sorted(root.glob(pattern)):
            for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
                if line.lstrip().startswith('#'):
                    continue
                for match in REFERENCE.finditer(line):
                    key = (match['repo'], match['tag'], match['digest'])
                    ref = found.setdefault(key, Reference(match['repo'], match['tag'], match['digest']))
                    ref.where.append(f'{path.relative_to(root).as_posix()}:{number}')
    return list(found.values())


def split_repo(repo: str) -> tuple[str, str]:
    """Splits an image name into a registry host and a repository path."""
    first, _, rest = repo.partition('/')
    if rest and ('.' in first or ':' in first or first == 'localhost'):
        host, path = first, rest
    else:
        host, path = 'registry-1.docker.io', repo
    if host in ('docker.io', 'index.docker.io'):
        host = 'registry-1.docker.io'
    if host == 'registry-1.docker.io' and '/' not in path:
        path = f'library/{path}'
    return host, path


def parse_challenge(header: str) -> dict[str, str]:
    """Parses a WWW-Authenticate Bearer challenge into its parameters."""
    scheme, _, params = header.partition(' ')
    if scheme.lower() != 'bearer':
        return {}
    return {key.lower(): value for key, value in re.findall(r'(\w+)="([^"]*)"', params)}


Opener = Callable[[urllib.request.Request], tuple[int, dict[str, str], bytes]]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuses redirects: urllib would turn a HEAD into a counted GET and resend the token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def http_open(request: urllib.request.Request) -> tuple[int, dict[str, str], bytes]:
    """Sends a request and returns the status, lower-cased headers and body."""
    try:
        with OPENER.open(request, timeout=TIMEOUT) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as error:
        return error.code, {k.lower(): v for k, v in error.headers.items()}, error.read()


def current_digest(repo: str, tag: str, opener: Opener = http_open) -> str:
    """Returns the digest the registry serves for repo:tag, logging in anonymously if asked to."""
    host, path = split_repo(repo)
    url = f'https://{host}/v2/{path}/manifests/{urllib.parse.quote(tag)}'
    headers = {'Accept': ACCEPT, 'User-Agent': 'cacti-image-digest-check'}

    status, response_headers, _ = opener(urllib.request.Request(url, headers=headers, method='HEAD'))
    if status == 401:
        challenge = parse_challenge(response_headers.get('www-authenticate', ''))
        realm = challenge.get('realm', '')
        if not realm.startswith('https://'):
            raise LookupError(f'{host} asked for an unsupported login')
        query = {key: challenge[key] for key in ('service', 'scope') if key in challenge}
        query.setdefault('scope', f'repository:{path}:pull')
        token_url = f"{realm}{'&' if '?' in realm else '?'}{urllib.parse.urlencode(query)}"
        token_status, _, body = opener(urllib.request.Request(token_url, headers={'User-Agent': headers['User-Agent']}))
        if token_status != 200:
            raise LookupError(f'{host} refused an anonymous token (HTTP {token_status})')
        data = json.loads(body)
        token = (data.get('token') or data.get('access_token')) if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise LookupError(f'{host} returned no token')
        headers['Authorization'] = f'Bearer {token}'
        status, response_headers, _ = opener(urllib.request.Request(url, headers=headers, method='HEAD'))

    if status != 200:
        raise LookupError(f'{repo}:{tag} lookup failed (HTTP {status})')
    digest = response_headers.get('docker-content-digest', '')
    if not DIGEST.match(digest):
        raise LookupError(f'{repo}:{tag} lookup returned no sha256 digest')
    return digest.removeprefix('sha256:')


def check(references: list[Reference], opener: Opener = http_open) -> dict[str, list[dict[str, object]]]:
    """Looks up each distinct image once and sorts the references into stale and failed."""
    report: dict[str, list[dict[str, object]]] = {'stale': [], 'errors': [], 'current': []}
    cache: dict[str, str | LookupError] = {}
    for ref in sorted(references, key=lambda r: (r.image, r.digest)):
        if ref.image not in cache:
            try:
                cache[ref.image] = current_digest(ref.repo, ref.tag, opener)
            except (LookupError, OSError, ValueError, http.client.HTTPException) as error:
                cache[ref.image] = LookupError(str(error))
        result = cache[ref.image]
        entry: dict[str, object] = {'image': ref.image, 'pinned': ref.digest, 'where': ref.where}
        if isinstance(result, LookupError):
            entry['error'] = str(result)
            report['errors'].append(entry)
        else:
            entry['current'] = result
            report['stale' if result != ref.digest else 'current'].append(entry)
    return report


def markdown(report: dict[str, list[dict[str, object]]]) -> str:
    """Renders the report as the body of the tracking issue."""
    lines = []
    if report['stale']:
        lines += [
            'These pinned images no longer match the digest their tag points to.',
            'Dependabot cannot update them; move each pin to the current digest',
            '(or to a newer tag) after checking the image.',
            '',
            '| Image | Pinned | Current | Where |',
            '| --- | --- | --- | --- |',
        ]
        for entry in report['stale']:
            where = '<br>'.join(f'`{w}`' for w in cast(list[str], entry['where']))
            lines.append(
                f"| `{entry['image']}` | `{str(entry['pinned'])[:12]}` | `{str(entry['current'])[:12]}` | {where} |"
            )
        lines.append('')
    if report['errors']:
        lines += ['These images could not be checked:', '', '| Image | Error | Where |', '| --- | --- | --- |']
        for entry in report['errors']:
            where = '<br>'.join(f'`{w}`' for w in cast(list[str], entry['where']))
            error = str(entry['error']).replace('`', "'").replace('|', '/')
            lines.append(f"| `{entry['image']}` | `{error}` | {where} |")
        lines.append('')
    if not report['stale'] and not report['errors']:
        lines.append('Every pinned image digest matches its tag.')
    lines.append(f"Checked {sum(len(v) for v in report.values())} pinned references.")
    return '\n'.join(lines) + '\n'


def main(argv: list[str] | None = None, opener: Opener = http_open) -> int:
    parser = argparse.ArgumentParser(description='Report container image digests that no longer match their tags.')
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--json', type=Path)
    parser.add_argument('--markdown', type=Path)
    args = parser.parse_args(argv)

    report = check(find_references(args.root), opener)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    body = markdown(report)
    if args.markdown:
        args.markdown.write_text(body, encoding='utf-8')
    sys.stdout.write(body)
    return 1 if report['errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
