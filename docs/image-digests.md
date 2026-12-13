# Image digest check (`image-digests.yml`)

`.github/workflows/image-digests.yml` runs every Monday and on demand in this
repository. It is not a reusable workflow.

Dependabot keeps actions and lockfiles current. It does not update a container
image pinned as `name:tag@sha256:<digest>` inside a `run:` script
(`docker run ...`), a `services:` block or a document. Such a pin keeps
pulling the old image after the tag has moved to a rebuild, for example one
with security fixes in its base image.

The workflow has two jobs:

1. `check` (`contents: read`) runs `scripts/check_image_digests.py`. The
   script finds every `name:tag@sha256:<digest>` reference in
   `.github/workflows/`, `actions/*/action.yml` and `docs/*.md`, skipping
   comment lines. It asks each registry anonymously which digest the tag
   points to now, using the registry's own token endpoint, so it works for
   Docker Hub and `ghcr.io`. It sends `HEAD` requests only, which Docker Hub
   does not count against its pull limit, and refuses redirects. It needs no
   token or third-party action, and writes the report to the job summary.
2. `report` (`issues: write` only, no checkout and no actions) keeps one
   issue titled "Stale container image digests":
   - When a pin is stale, it opens the issue, or updates the open one, with
     the table, including any lookups that failed.
   - When lookups failed but no pin is stale, it fails the run instead of
     opening an issue, since that is usually a registry hiccup.
   - When everything matches again, it closes the issue with a comment.
   - It only considers open issues created by `github-actions[bot]`.

A digest counts as stale when it differs from the one the tag resolves to
now: the index digest for a multi-platform tag. To fix one, check the new
image, then replace the digest in every place the table lists, or move to a
newer tag.

## Running it locally

```sh
python3 scripts/check_image_digests.py | jq -r .markdown
```

The script prints a JSON report and exits 1 when a lookup failed, 0
otherwise, whether or not any pin is stale.

## Tests

`tests/image-digests.sh` checks the permissions, pins, credentials and
triggers. It runs the report step with a stand-in `gh` for each case: open,
update, close, nothing to do, and missing counts. It also runs
`tests/python/test_image_digests.py`, which tests reference discovery, the
registry name mapping, the anonymous token flow, error handling and the
Markdown against a fake registry, with no network access.
