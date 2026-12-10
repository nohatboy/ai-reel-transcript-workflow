"""Session material extracted from a TikTok web HAR capture.

The free pipeline relies on the browser session cookies captured in a HAR file
(DevTools → Network → *Save all as HAR*). Signatures (X-Bogus & co) baked into
the captured URLs stay accepted long after capture, so this module only needs
to locate the right entries and hand out their cookies/headers/base params.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qsl, urlparse

API_PATH = "/api/drama/episode/item_list/"
THEME_PATH = "/api/drama/theme/drama_list/"
CATEGORY_PATH = "/api/drama/filter/category_list/"

# Legacy entry indices in the original capture, used only as a fallback when
# the HAR carries no matching URL (e.g. a trimmed export).
_FALLBACK_API_ENTRY = 425
_FALLBACK_VIDEO_ENTRY = 454
_FALLBACK_THEME_ENTRY = 132
_FALLBACK_CATEGORY_ENTRY = 131


class HarError(RuntimeError):
    """Raised when the HAR file cannot provide the needed session material."""


@dataclass(frozen=True)
class EntryMaterial:
    """Headers + query params captured for one request."""

    url: str
    headers: dict[str, str]  # lower-cased header names
    params: dict[str, str]  # query string params

    def header(self, *names: str) -> str:
        for name in names:
            if name in self.headers:
                return self.headers[name]
        raise HarError(f"header {names[0]!r} missing in HAR entry for {urlparse(self.url).path!r}")

    @property
    def cookie(self) -> str:
        return self.header("cookie")


class HarSource:
    """Parses a HAR capture once and exposes the entries the client needs."""

    def __init__(self, har_path: str | Path):
        self.path = Path(har_path)
        if not self.path.is_file():
            raise HarError(f"HAR file not found: {self.path}")
        if self.path.stat().st_size == 0:
            raise HarError(f"HAR file is empty: {self.path}")
        self._log = json.loads(self.path.read_text(encoding="utf-8"))["log"]

    def _entries(self) -> list[dict]:
        return self._log.get("entries") or []

    def _find(self, path_contains: str, fallback: int) -> EntryMaterial:
        """Latest matching entry by URL substring, else the legacy index."""
        best = None
        for entry in self._entries():
            url = (entry.get("request") or {}).get("url") or ""
            if path_contains in url:
                best = entry  # keep the last match — the freshest capture
        if best is None and 0 <= fallback < len(self._entries()):
            best = self._entries()[fallback]
        if best is None:
            raise HarError(f"no HAR entry matching {path_contains!r} in {self.path.name}")
        request = best["request"]
        headers = {h["name"].lower(): h["value"] for h in request.get("headers", [])}
        params = dict(parse_qsl(urlparse(request["url"]).query, keep_blank_values=True))
        return EntryMaterial(url=request["url"], headers=headers, params=params)

    def _find_cdn_video(self) -> EntryMaterial:
        """A captured video-segment request (holds the download cookie set).

        Cookie-bearing video requests sit on hosts like
        ``v16-webapp-prime.tiktok.com`` with a ``/video/tos/`` path; prefetches
        to ``*.tiktokcdn-*`` are cookieless, so match on path + cookie, not host.
        """
        for entry in reversed(self._entries()):
            request = entry.get("request") or {}
            url = request.get("url") or ""
            if "/video/tos/" not in urlparse(url).path:
                continue
            headers = {h["name"].lower(): h["value"] for h in request.get("headers", [])}
            if headers.get("cookie"):
                return EntryMaterial(url=url, headers=headers, params={})
        return self._find("/video/tos/", _FALLBACK_VIDEO_ENTRY)

    # -- public accessors -------------------------------------------------

    def episode_api(self) -> EntryMaterial:
        """Session for /api/drama/episode/item_list/ (per-drama episode lists)."""
        return self._find(API_PATH, _FALLBACK_API_ENTRY)

    def theme_api(self) -> EntryMaterial:
        """Session for /api/drama/theme/drama_list/ (discovery tabs)."""
        return self._find(THEME_PATH, _FALLBACK_THEME_ENTRY)

    def category_api(self) -> EntryMaterial:
        """Session for /api/drama/filter/category_list/."""
        return self._find(CATEGORY_PATH, _FALLBACK_CATEGORY_ENTRY)

    def video_cdn(self) -> EntryMaterial:
        """Cookie/UA set for downloading episode videos (403 without it)."""
        return self._find_cdn_video()


def find_har(directory: str | Path = ".") -> Path:
    """Newest non-empty ``*.har`` with 'tiktok' in its name under *directory*."""
    candidates = [
        p for p in Path(directory).glob("*.har")
        if "tiktok" in p.name.lower() and p.stat().st_size > 0
    ]
    if not candidates:
        raise HarError(f"no TikTok *.har file found in {Path(directory).resolve()}")
    return max(candidates, key=lambda p: p.stat().st_mtime)
