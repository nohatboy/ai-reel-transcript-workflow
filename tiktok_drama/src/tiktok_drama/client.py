"""Client for TikTok ShortDrama — discovery, episode lists, video & caption download.

Everything runs with the browser session captured in a HAR file; see `har.py`.
Proven constraints encoded here:

* Stale URL signatures (X-Bogus & co) from the capture stay accepted — only the
  business params (``dramaID``, ``cursor``, ``count``, ``themeType``, ...) are
  rewritten per request.
* Episode videos download ONLY with the session cookie (403 otherwise) plus a
  ``https://www.tiktok.com/`` referer/origin.
* Caption VTTs are cookieless public URLs.
* A local proxy (default ``127.0.0.1:8118``) is used when reachable; requests
  fall back to a direct connection otherwise.
"""
from __future__ import annotations

import enum
import json
import os
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from pathlib import Path
from typing import Any

import requests

from .har import HarSource, HarError, find_har
from .models import CategoryGroup, Drama, Episode
from .subtitles import vtt_to_srt


def _relay_log(message: str) -> None:
    """stdout line — the dashboard worker captures it, the CLI shows it."""
    print(f"[tiktok-drama] {message}", flush=True)

BASE = "https://www.tiktok.com"
SHORTDRAMA_REFERER = f"{BASE}/shortdrama"
LOCAL_PROXY = "http://127.0.0.1:8118"
DEFAULT_COUNT_EPISODES = 24
DEFAULT_COUNT_DRAMAS = 20
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:158.0) Gecko/20100101 Firefox/158.0"


class Theme(enum.IntEnum):
    """The three tabs of the shortdrama page plus its default feed.

    Mapping extracted from the page JS: ``{key:"latest",themeType:9}``,
    ``{key:"rankingTrending"/"rankingNew",themeType:7/8}``, default 10 for All.
    """

    RANKING_TRENDING = 7
    RANKING_NEW = 8
    LATEST = 9
    ALL = 10

    @classmethod
    def from_name(cls, name: str) -> "Theme":
        names = {
            "all": cls.ALL, "ranking-trending": cls.RANKING_TRENDING,
            "trending": cls.RANKING_TRENDING, "ranking-new": cls.RANKING_NEW,
            "new": cls.RANKING_NEW, "latest": cls.LATEST,
        }
        key = name.strip().lower()
        if key not in names:
            valid = ", ".join(sorted(set(names) | {str(t.value) for t in cls}))
            raise ValueError(f"unknown theme {name!r} (valid: {valid})")
        return names[key]


class TikTokDramaError(RuntimeError):
    """Base error for the client."""


class APIError(TikTokDramaError):
    """Non-200 or malformed API response after retries."""

    def __init__(self, url: str, status: int, body: str = ""):
        super().__init__(f"HTTP {status} from {url}: {body[:200]}")
        self.status = status


def resolve_proxy(mode: str | None = "auto") -> dict[str, str] | None:
    """Proxy dict for requests — ``auto`` probes the known local proxy."""
    if mode in (None, "", "none", "direct"):
        return None
    if mode != "auto":
        return {"http": mode, "https": mode}
    try:
        requests.head(BASE, proxies={"http": LOCAL_PROXY, "https": LOCAL_PROXY}, timeout=3)
        return {"http": LOCAL_PROXY, "https": LOCAL_PROXY}
    except requests.RequestException:
        return None


class TikTokDramaClient:
    """High-level client over the three shortdrama APIs + CDN downloads."""

    def __init__(
        self,
        har_path: str | Path | None = None,
        proxy: str | None = "auto",
        timeout: float = 60.0,
        session: requests.Session | None = None,
    ):
        self.har = HarSource(har_path if har_path is not None else find_har())
        self.proxies = resolve_proxy(proxy)
        self.timeout = timeout
        self.session = session or requests.Session()
        self._api = self.har.episode_api()
        self._theme = self.har.theme_api()
        self._category = self.har.category_api()
        self._cdn = self.har.video_cdn()

    # -- low-level helpers ------------------------------------------------

    def _headers(self, cookie: str, referer: str = SHORTDRAMA_REFERER) -> dict[str, str]:
        return {"user-agent": USER_AGENT, "cookie": cookie, "referer": referer,
                "accept": "application/json, text/plain, */*"}

    def _get_json(self, url: str, headers: dict[str, str], retries: int = 3) -> dict:
        last_exc: Exception | None = None
        for attempt in range(1, retries + 1):
            try:
                r = self.session.get(url, headers=headers, proxies=self.proxies, timeout=self.timeout)
            except requests.RequestException as exc:
                last_exc = exc
            else:
                if r.status_code == 200 and r.content:
                    try:
                        return r.json()
                    except ValueError as exc:
                        raise APIError(url, 200, f"non-JSON body ({len(r.content)}B)") from exc
                if r.status_code in (400, 403, 404):  # deterministic — no retry
                    raise APIError(url, r.status_code, r.text)
                last_exc = APIError(url, r.status_code, r.text)
            if attempt < retries:
                time.sleep(2.0 * attempt)
        raise TikTokDramaError(f"GET {url} failed after {retries} attempts: {last_exc}")

    @staticmethod
    def _rebuild(entry_url: str, overrides: dict[str, str]) -> str:
        from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse
        parsed = urlparse(entry_url)
        query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        query.update(overrides)
        return urlunparse(parsed._replace(query=urlencode(query)))

    # -- discovery ---------------------------------------------------------

    def categories(self) -> list[CategoryGroup]:
        """Filter rows of the shortdrama page (settings/characters/stories/releases)."""
        url = self._rebuild(self._category.url, {})
        data = self._get_json(url, self._headers(self._category.cookie))
        groups = [CategoryGroup.from_api(g) for g in data.get("dramaCategoryLists", [])]
        if not groups:
            raise TikTokDramaError(f"category_list returned no groups ({url})")
        return groups

    def dramas_page(
        self,
        theme: Theme | int | str = Theme.ALL,
        tag_ids: Sequence[str] = (),
        date_type: int | None = None,
        cursor: str = "0",
        page_size: int = DEFAULT_COUNT_DRAMAS,
    ) -> tuple[list[Drama], str]:
        """Fetch ONE discovery-feed page → (dramas, next_cursor); "" = end.

        *tag_ids* filters the All feed by the tag IDs attached to each drama.
        TikTok's ``tagIDList`` handling is inconsistent across category groups,
        so apply this exact match locally while retaining the feed cursor.
        *date_type* 1/2 = releases of the last 7/30 days.
        """
        theme = theme if isinstance(theme, Theme) else Theme(theme if isinstance(theme, int) else Theme.from_name(str(theme)))
        overrides: dict[str, str] = {"themeType": str(int(theme)), "cursor": str(cursor), "count": str(page_size)}
        if date_type is not None:
            overrides["categoryDateType"] = str(date_type)
        url = self._rebuild(self._theme.url, overrides)
        data = self._get_json(url, self._headers(self._theme.cookie))
        raw_dramas = data.get("dramaList", [])
        if tag_ids:
            selected = set(tag_ids)
            raw_dramas = [
                raw for raw in raw_dramas
                if selected.issubset({
                    str(tag.get("tagID"))
                    for tag in (raw.get("themes") or [])
                    if tag.get("tagID") is not None
                })
            ]
        dramas = [Drama.from_api(raw) for raw in raw_dramas]
        next_cursor = str(data.get("cursor") or "") if data.get("hasMore") else ""
        return dramas, next_cursor

    def iter_dramas(
        self,
        theme: Theme | int | str = Theme.ALL,
        tag_ids: Sequence[str] = (),
        date_type: int | None = None,
        page_size: int = DEFAULT_COUNT_DRAMAS,
        max_pages: int = 10,
        start_cursor: str = "0",
    ) -> Iterator[Drama]:
        """Yield series cards from the discovery feed, following its cursor."""
        cursor = start_cursor
        for _ in range(max_pages):
            dramas, cursor = self.dramas_page(theme=theme, tag_ids=tag_ids,
                                              date_type=date_type, cursor=cursor,
                                              page_size=page_size)
            yield from dramas
            if not cursor:
                return

    def dramas(self, **kwargs: Any) -> list[Drama]:
        return list(self.iter_dramas(**kwargs))

    # -- episodes ----------------------------------------------------------

    def iter_episodes(self, drama_id: int | str, page_size: int = DEFAULT_COUNT_EPISODES,
                      max_pages: int = 10) -> Iterator[Episode]:
        """Yield a drama's episodes in order, following the integer cursor."""
        overrides = {"dramaID": str(drama_id), "cursor": "0", "count": str(page_size)}
        cursor = 0
        for _ in range(max_pages):
            overrides["cursor"] = str(cursor)
            url = self._rebuild(self._api.url, overrides)
            referer = f"{BASE}/shortdrama/episode/{drama_id}/1"
            data = self._get_json(url, self._headers(self._api.cookie, referer))
            items = data.get("itemList", [])
            for raw in items:
                yield Episode.from_api(raw, drama_id=str(drama_id))
            if not data.get("hasMore"):
                return
            cursor = int(data.get("cursor") or cursor + len(items))

    def episodes(self, drama_id: int | str, **kwargs: Any) -> list[Episode]:
        return list(self.iter_episodes(drama_id, **kwargs))

    # -- downloads ----------------------------------------------------------

    def download_video(self, episode: Episode, dest: str | Path, referer: str = BASE) -> Path:
        """Stream the episode video (session cookie required by the CDN).

        When TIKTOK_RELAY_BASE + TIKTOK_RELAY_TOKEN are set, the CDN fetch goes
        through the Cloudflare relay first (workers.dev is reachable from Iran
        WITHOUT the VPN and measured ~2× the tunnel speed) — any relay failure
        falls back to the classic session/proxy path."""
        url = episode.play_addr or episode.download_addr
        if not url:
            raise TikTokDramaError(f"episode {episode.episode_id} has no video URL")
        cdn_ua = self._cdn.header("user-agent") or USER_AGENT
        headers = {"user-agent": cdn_ua,
                   "cookie": self._cdn.cookie, "referer": referer, "origin": BASE}
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        relay_base = os.environ.get("TIKTOK_RELAY_BASE", "").rstrip("/")
        relay_token = os.environ.get("TIKTOK_RELAY_TOKEN", "")
        if relay_base and relay_token:
            from urllib.parse import quote
            relay_url = (f"{relay_base}/dl?k={quote(relay_token)}"
                         f"&url={quote(url, safe='')}")
            relay_headers = {"user-agent": USER_AGENT, "x-relay-ua": cdn_ua,
                             "x-relay-cookie": self._cdn.cookie}
            for relay_attempt in (1, 2):  # mid-stream resets are per-connection — a fresh retry usually completes
                try:
                    r = requests.get(relay_url, headers=relay_headers,
                                     proxies={"http": None, "https": None}, timeout=300, stream=True)
                    if r.status_code != 200:
                        _relay_log(f"relay download HTTP {r.status_code}")
                        break  # an HTTP error repeats — go to the session path
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    with tmp.open("wb") as f:
                        for chunk in r.iter_content(chunk_size=1 << 20):
                            f.write(chunk)
                    tmp.replace(dest)
                    return dest
                except Exception as exc:  # noqa: BLE001 — relay is an optimization, never a hard dependency
                    _relay_log(f"relay attempt {relay_attempt} failed ({exc}) — retrying")
                    time.sleep(1.5)
            _relay_log("relay path exhausted — falling back to session/proxy path")
        last_status = 0
        for attempt in (1, 2, 3):
            try:
                with self.session.get(url, headers=headers, proxies=self.proxies,
                                      timeout=300, stream=True) as r:
                    last_status = r.status_code
                    if r.status_code != 200:
                        raise APIError(url, r.status_code)
                    tmp = dest.with_suffix(dest.suffix + ".part")
                    with tmp.open("wb") as f:
                        for chunk in r.iter_content(1 << 16):
                            f.write(chunk)
                    tmp.replace(dest)
                    return dest
            except (requests.RequestException, APIError) as exc:
                last_status = getattr(exc, "status", 0) or last_status
                if attempt == 3:
                    raise TikTokDramaError(
                        f"video download failed for {episode.episode_id} "
                        f"(last HTTP {last_status}; cookie session may be expired)") from exc
                time.sleep(2.0 * attempt)
        raise TikTokDramaError("unreachable")

    def download_caption(self, episode: Episode, dest: str | Path, lang: str = "en",
                         to_srt: bool = True, raw_dest: str | Path | None = None) -> Path | None:
        """Download one caption track (cookieless); converts VTT → SRT by default."""
        track = episode.caption(lang)
        if track is None:
            return None
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = self.session.get(track.url, headers={"user-agent": USER_AGENT, "referer": BASE},
                             proxies=self.proxies, timeout=self.timeout)
        if r.status_code != 200 or not r.text.startswith("WEBVTT"):
            raise APIError(track.url, r.status_code, r.text[:120])
        if raw_dest is not None:
            Path(raw_dest).write_bytes(r.content)
        if to_srt:
            dest.write_text(vtt_to_srt(r.content.decode("utf-8")), encoding="utf-8")
        else:
            dest.write_bytes(r.content)
        return dest

    def download_cover(self, episode: Episode, dest: str | Path) -> Path:
        """Episode thumbnail (originCover) — cookieless public CDN URL."""
        if not episode.cover:
            raise TikTokDramaError(f"episode {episode.episode_id} has no cover URL")
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = self.session.get(episode.cover, headers={"user-agent": USER_AGENT, "referer": BASE},
                             proxies=self.proxies, timeout=self.timeout)
        if r.status_code != 200 or len(r.content) < 100:
            raise APIError(episode.cover, r.status_code, r.content[:60])
        dest.write_bytes(r.content)
        return dest

    def download_episode(self, episode: Episode, outdir: str | Path, index: int = 1,
                         lang: str = "en", srt: bool = True, overwrite: bool = False) -> dict[str, Any]:
        """Download video + caption as an ``epNN.mp4`` / ``epNN.<lang>.srt`` pair."""
        outdir = Path(outdir)
        prefix = f"ep{index:02d}"
        result: dict[str, Any] = {"episode": index, "id": episode.episode_id, "video": None, "caption": None}
        mp4 = outdir / f"{prefix}.mp4"
        if not overwrite and mp4.exists() and mp4.stat().st_size > 0:
            result["video"] = mp4.stat().st_size
        else:
            self.download_video(episode, mp4)
            result["video"] = mp4.stat().st_size
        ext = "srt" if srt else "vtt"
        sub = outdir / f"{prefix}.{lang}.{ext}"
        if not sub.exists():
            self.download_caption(episode, sub, lang=lang, to_srt=srt)
        if sub.exists():
            result["caption"] = sub.stat().st_size
        return result

    def download_drama(
        self,
        drama_id: int | str,
        outdir: str | Path | None = None,
        eps: str = "all",
        workers: int = 4,
        lang: str = "en",
        srt: bool = True,
    ) -> dict[str, Any]:
        """Bulk-download episodes 1..N of a drama into ``drama_<id>/`` + manifest.

        *eps* is ``"all"`` or a spec like ``"3,5-9"``.
        """
        all_eps = self.episodes(drama_id)
        wanted = _parse_eps_spec(eps, len(all_eps))
        chosen = [(i + 1, e) for i, e in enumerate(all_eps) if (i + 1) in wanted]
        outdir = Path(outdir) if outdir else Path(f"drama_{drama_id}")
        outdir.mkdir(parents=True, exist_ok=True)

        def job(item: tuple[int, Episode]) -> dict[str, Any]:
            idx, ep = item
            try:
                return self.download_episode(ep, outdir, index=idx, lang=lang, srt=srt)
            except TikTokDramaError as exc:
                return {"episode": idx, "id": ep.episode_id, "video": f"FAILED: {exc}", "caption": None}

        results: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            futures = {pool.submit(job, item): item[0] for item in chosen}
            for future in as_completed(futures):
                results.append(future.result())
        results.sort(key=lambda r: r["episode"])
        manifest = outdir / "manifest.json"
        manifest.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        ok_v = sum(1 for r in results if isinstance(r["video"], int))
        ok_s = sum(1 for r in results if isinstance(r["caption"], int))
        return {"outdir": str(outdir.resolve()), "total": len(results),
                "videos_ok": ok_v, "captions_ok": ok_s,
                "manifest": str(manifest), "results": results}

    # -- misc ---------------------------------------------------------------

    def to_dict(self, obj: Any) -> Any:
        """JSON-safe dump for models (convenience for callers/CLI)."""
        if hasattr(obj, "__dataclass_fields__"):
            return {k: self.to_dict(v) for k, v in asdict(obj).items()}
        return obj


def _parse_eps_spec(spec: str, total: int) -> set[int]:
    if spec.strip().lower() in ("all", ""):
        return set(range(1, total + 1))
    wanted: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-", 1)
            wanted.update(range(int(lo), int(hi) + 1))
        elif part:
            wanted.add(int(part))
    out_of_range = sorted(n for n in wanted if not 1 <= n <= total)
    if out_of_range:
        raise TikTokDramaError(f"episode(s) {out_of_range} out of range (1..{total})")
    return wanted


__all__ = [
    "TikTokDramaClient", "TikTokDramaError", "APIError", "HarError", "Theme",
    "resolve_proxy", "find_har", "LOCAL_PROXY",
]
