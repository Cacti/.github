"""Tests for scripts/check_image_digests.py, with a fake registry.

Copyright (C) 2004-2026 The Cacti Group. GPL-2.0-or-later.
"""

import contextlib
import http.client
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

# The scripts are the "scripts" package at the repository root, as the
# workflows run them; this keeps the tests independent of the working directory.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts import check_image_digests as cid  # noqa: E402

OLD = '1' * 64
NEW = '2' * 64


class FakeRegistry:
    """Answers like Docker Hub: 401 with a Bearer challenge, then the digest for a token."""

    def __init__(self, digests, token='t0ken', realm='https://auth.example.test/token'):
        self.digests = digests
        self.token = token
        self.realm = realm
        self.requests = []

    def __call__(self, request: urllib.request.Request):
        url = request.full_url
        self.requests.append((request.get_method(), url, dict(request.header_items())))
        if url.startswith(self.realm):
            return 200, {}, json.dumps({'token': self.token}).encode()
        if request.get_header('Authorization') != f'Bearer {self.token}':
            challenge = f'Bearer realm="{self.realm}",service="registry.example.test",scope="repository:x:pull"'
            return 401, {'www-authenticate': challenge}, b''
        for (host, path, tag), digest in self.digests.items():
            if url == f'https://{host}/v2/{path}/manifests/{tag}':
                return 200, {'docker-content-digest': f'sha256:{digest}'}, b''
        return 404, {}, b''


class ImageDigestTest(unittest.TestCase):
    def write(self, root: Path, name: str, text: str) -> None:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def test_finds_references_in_workflows_actions_and_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, '.github/workflows/a.yml', f'image: mariadb:11.8@sha256:{OLD}\n')
            self.write(root, '.github/workflows/b.yml', f'  docker run ghcr.io/o/tool:v1@sha256:{NEW} x\n')
            self.write(root, 'actions/x/action.yml', f'        rhysd/actionlint:1.7.12@sha256:{OLD} -color\n')
            self.write(root, 'docs/x.md', f'    image: mariadb:11.8@sha256:{OLD}\n# commented: node:1@sha256:{OLD}\n')
            self.write(root, 'docs/y.md', f'registry.example.test:5000/team/app:2@sha256:{NEW}\n')
            self.write(root, 'tests/ignored.sh', f'node:24@sha256:{OLD}\n')
            refs = {(r.image, r.digest): r.where for r in cid.find_references(root)}
            self.assertEqual(
                refs,
                {
                    ('mariadb:11.8', OLD): ['.github/workflows/a.yml:1', 'docs/x.md:1'],
                    ('ghcr.io/o/tool:v1', NEW): ['.github/workflows/b.yml:1'],
                    ('rhysd/actionlint:1.7.12', OLD): ['actions/x/action.yml:1'],
                    ('registry.example.test:5000/team/app:2', NEW): ['docs/y.md:1'],
                },
            )

    def test_split_repo(self):
        self.assertEqual(cid.split_repo('mariadb'), ('registry-1.docker.io', 'library/mariadb'))
        self.assertEqual(cid.split_repo('rhysd/actionlint'), ('registry-1.docker.io', 'rhysd/actionlint'))
        self.assertEqual(cid.split_repo('docker.io/library/node'), ('registry-1.docker.io', 'library/node'))
        self.assertEqual(cid.split_repo('ghcr.io/google/osv-scanner'), ('ghcr.io', 'google/osv-scanner'))
        self.assertEqual(cid.split_repo('localhost:5000/x'), ('localhost:5000', 'x'))

    def test_current_digest_logs_in_anonymously(self):
        registry = FakeRegistry({('registry-1.docker.io', 'library/mariadb', '11.8'): NEW})
        self.assertEqual(cid.current_digest('mariadb', '11.8', registry), NEW)
        methods = [method for method, _, _ in registry.requests]
        self.assertEqual(methods, ['HEAD', 'GET', 'HEAD'])
        token_url = registry.requests[1][1]
        self.assertIn('service=registry.example.test', token_url)
        self.assertIn('scope=repository%3Ax%3Apull', token_url)
        self.assertIn('application/vnd.oci.image.index.v1+json', registry.requests[0][2]['Accept'])

    def test_current_digest_rejects_a_plain_http_realm(self):
        registry = FakeRegistry({}, realm='http://auth.example.test/token')
        with self.assertRaisesRegex(LookupError, 'unsupported login'):
            cid.current_digest('mariadb', '11.8', registry)

    def test_current_digest_rejects_a_token_that_is_not_an_object(self):
        registry = FakeRegistry({})

        def opener(request):
            if request.full_url.startswith(registry.realm):
                return 200, {}, b'["not", "an", "object"]'
            return registry(request)

        with self.assertRaisesRegex(LookupError, 'no token'):
            cid.current_digest('mariadb', '11.8', opener)

    def test_check_records_a_broken_connection_as_an_error(self):
        def opener(request):
            raise http.client.IncompleteRead(b'')

        report = cid.check([cid.Reference('mariadb', '11.8', OLD, ['a.yml:1'])], opener)
        self.assertEqual([e['image'] for e in report['errors']], ['mariadb:11.8'])

    def test_current_digest_reports_a_missing_tag(self):
        with self.assertRaisesRegex(LookupError, 'HTTP 404'):
            cid.current_digest('mariadb', '0.0', FakeRegistry({}))

    def test_current_digest_rejects_a_bad_digest_header(self):
        def opener(request):
            return 200, {'docker-content-digest': 'sha256:zz'}, b''

        with self.assertRaisesRegex(LookupError, 'no sha256 digest'):
            cid.current_digest('ghcr.io/o/x', '1', opener)

    def test_check_sorts_stale_current_and_errors(self):
        refs = [
            cid.Reference('mariadb', '11.8', OLD, ['a.yml:1']),
            cid.Reference('mariadb', '11.8', NEW, ['b.yml:2']),
            cid.Reference('ghcr.io/o/gone', '1', OLD, ['c.yml:3']),
        ]
        registry = FakeRegistry({('registry-1.docker.io', 'library/mariadb', '11.8'): NEW})
        report = cid.check(refs, registry)
        self.assertEqual([e['where'] for e in report['stale']], [['a.yml:1']])
        self.assertEqual([e['where'] for e in report['current']], [['b.yml:2']])
        self.assertEqual([e['image'] for e in report['errors']], ['ghcr.io/o/gone:1'])
        # The same image is looked up once.
        heads = [url for method, url, _ in registry.requests if method == 'HEAD' and 'mariadb' in url]
        self.assertEqual(len(heads), 2)

    def test_markdown(self):
        report = {
            'stale': [{'image': 'mariadb:11.8', 'pinned': OLD, 'current': NEW, 'where': ['a.yml:1', 'b.md:2']}],
            'errors': [{'image': 'x:1', 'pinned': OLD, 'error': 'x:1 lookup failed (HTTP 404)', 'where': ['c.yml:3']}],
            'current': [],
        }
        body = cid.markdown(report)
        self.assertIn('| `mariadb:11.8` | `111111111111` | `222222222222` | `a.yml:1`<br>`b.md:2` |', body)
        self.assertIn('| `x:1` | `x:1 lookup failed (HTTP 404)` | `c.yml:3` |', body)
        self.assertIn('Checked 2 pinned references.', body)
        self.assertIn(
            'Every pinned image digest matches its tag.', cid.markdown({'stale': [], 'errors': [], 'current': []})
        )

    def test_main_prints_the_json_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write(root, '.github/workflows/a.yml', f'image: mariadb:11.8@sha256:{OLD}\n')
            registry = FakeRegistry({('registry-1.docker.io', 'library/mariadb', '11.8'): NEW})
            cwd = os.getcwd()
            try:
                os.chdir(tmp)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(cid.main([], registry), 0)
                report = json.loads(out.getvalue())
                self.assertEqual(len(report['stale']), 1)
                self.assertIn('`mariadb:11.8`', report['markdown'])
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cid.main([], FakeRegistry({})), 1)
            finally:
                os.chdir(cwd)


if __name__ == '__main__':
    unittest.main()
