"""Minimal GitHub Releases client.

Stdlib only (urllib.request + json + hashlib) so installing the
cnuas-tools wheel doesn't drag in requests/httpx.  All endpoints are
the public, unauthenticated REST v3 GET surface --- enough to:

  * resolve "latest" or a tagged release for ``owner/repo``
  * enumerate asset name + browser_download_url + size
  * stream-download an asset with a sha256 check

For *publishing* releases (the ``cnuas-tools release publish`` flow)
we shell out to the ``gh`` CLI because re-implementing the multipart
upload + auth shuffle in stdlib isn't worth the maintenance cost.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import os
import shutil
import urllib.error
import urllib.request
from pathlib import Path
from typing import Iterator

log = logging.getLogger(__name__)

# 5 MiB default chunk; tuned so a 10 MiB .deb finishes in two reads on
# a typical home connection without blowing out the progress display.
_CHUNK = 5 * 1024 * 1024
_GH_API = "https://api.github.com"
_UA = "cnuas-tools-deploy/1.0 (+https://github.com/PacketFive/cnuas)"


class ReleaseError(RuntimeError):
    """Raised when the GitHub Release API or asset download fails."""


@dataclasses.dataclass(frozen=True)
class Asset:
    """A single Release asset on GitHub."""

    name: str
    url: str
    size: int


@dataclasses.dataclass(frozen=True)
class Release:
    """A GitHub Release as exposed by the public REST API."""

    tag: str       # "v0.3.0"
    name: str      # human-readable
    body: str      # changelog (markdown)
    assets: tuple[Asset, ...]

    def find_asset(self, name: str) -> Asset | None:
        """Exact-name match (case-sensitive)."""
        for a in self.assets:
            if a.name == name:
                return a
        return None


def _http_get_json(url: str, *, token: str | None = None) -> object:
    """Do a JSON GET; transparently follow redirects.

    If ``GH_TOKEN`` (or the ``token`` arg) is set we send it; the API
    is happier when we do, especially under rate-limit pressure.
    """
    req = urllib.request.Request(url, headers={
        "User-Agent": _UA,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    })
    tok = token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if tok:
        req.add_header("Authorization", f"Bearer {tok}")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:400]
        raise ReleaseError(
            f"GET {url} failed: HTTP {e.code} {e.reason}\n{body}"
        ) from e
    except urllib.error.URLError as e:
        raise ReleaseError(f"GET {url} failed: {e.reason}") from e


def get_release(repo: str, tag: str | None = None) -> Release:
    """Fetch a single release.

    ``tag=None`` returns whatever GitHub considers the "latest"
    non-draft, non-prerelease tag.  An explicit tag bypasses that
    classification, so it works for prereleases too.
    """
    if tag is None:
        url = f"{_GH_API}/repos/{repo}/releases/latest"
    else:
        url = f"{_GH_API}/repos/{repo}/releases/tags/{tag}"
    data = _http_get_json(url)
    if not isinstance(data, dict):
        raise ReleaseError(f"unexpected API response shape for {url}")
    assets_raw = data.get("assets") or ()
    assets = tuple(
        Asset(
            name=a["name"],
            url=a["browser_download_url"],
            size=int(a.get("size") or 0),
        )
        for a in assets_raw
        if isinstance(a, dict) and "name" in a and "browser_download_url" in a
    )
    return Release(
        tag=data.get("tag_name") or tag or "",
        name=data.get("name") or "",
        body=data.get("body") or "",
        assets=assets,
    )


def download(asset: Asset, dest: Path, *, expected_sha256: str | None = None,
             progress: bool = True) -> Path:
    """Stream an asset to ``dest``; verify sha256 if provided.

    Returns the actual final path (always == ``dest`` on success).
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    h = hashlib.sha256()
    written = 0
    req = urllib.request.Request(asset.url, headers={"User-Agent": _UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp, open(tmp, "wb") as f:
            while True:
                chunk = resp.read(_CHUNK)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                written += len(chunk)
                if progress and asset.size:
                    pct = 100.0 * written / asset.size
                    print(
                        f"\r  {asset.name}: {written / 1e6:6.1f} / "
                        f"{asset.size / 1e6:6.1f} MB  ({pct:5.1f}%)",
                        end="", flush=True,
                    )
        if progress:
            print()
    except urllib.error.URLError as e:
        tmp.unlink(missing_ok=True)
        raise ReleaseError(f"download {asset.name} failed: {e.reason}") from e

    actual = h.hexdigest()
    if expected_sha256 and actual.lower() != expected_sha256.lower():
        tmp.unlink(missing_ok=True)
        raise ReleaseError(
            f"sha256 mismatch for {asset.name}:\n"
            f"  expected: {expected_sha256}\n"
            f"  actual:   {actual}"
        )
    tmp.replace(dest)
    log.info("downloaded %s (%d bytes, sha256=%s)", dest, written, actual)
    return dest


def iter_assets(release: Release, patterns: Iterator[str]) -> Iterator[Asset]:
    """Yield assets whose name matches any of ``patterns`` (fnmatch)."""
    import fnmatch
    seen: set[str] = set()
    pats = list(patterns)
    for a in release.assets:
        if a.name in seen:
            continue
        for p in pats:
            if fnmatch.fnmatch(a.name, p):
                seen.add(a.name)
                yield a
                break


def gh_cli_available() -> bool:
    """Return True if the ``gh`` CLI is on $PATH and authenticated."""
    if not shutil.which("gh"):
        return False
    import subprocess
    r = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    return r.returncode == 0
