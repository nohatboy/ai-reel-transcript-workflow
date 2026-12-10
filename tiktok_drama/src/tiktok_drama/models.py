"""Data models for the TikTok ShortDrama API payloads."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CaptionTrack:
    """One caption language attached to an episode (TikTok ships auto-gen English only)."""

    language_code: str
    language: str
    url: str
    is_auto_gen: bool
    is_original: bool
    translation_type: int
    subtitle_id: str
    format: str = "webvtt"

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> "CaptionTrack":
        return cls(
            language_code=raw.get("languageCode") or raw.get("language") or "?",
            language=raw.get("language") or "",
            url=raw.get("url") or next(iter(raw.get("urlList") or []), ""),
            is_auto_gen=bool(raw.get("isAutoGen")),
            is_original=bool(raw.get("isOriginalCaption")),
            translation_type=int(raw.get("translationType") or 0),
            subtitle_id=str(raw.get("claSubtitleID") or raw.get("subID") or ""),
            format=raw.get("captionFormat") or "webvtt",
        )


@dataclass(frozen=True)
class Episode:
    """One shortdrama episode with its video URLs and caption tracks."""

    # ids are strings end-to-end: they exceed JS Number.MAX_SAFE_INTEGER and
    # must survive JSON.parse in TypeScript clients unchanged
    episode_id: str
    drama_id: str | None = None
    desc: str = ""
    duration: int = 0  # seconds
    size: int = 0  # bytes
    play_addr: str = ""
    download_addr: str = ""
    cover: str = ""  # episode thumbnail (originCover), cookieless CDN URL
    captions: tuple[CaptionTrack, ...] = ()

    def caption(self, lang: str = "en") -> CaptionTrack | None:
        """First caption track whose language code starts with *lang*."""
        for track in self.captions:
            if track.language_code.lower().startswith(lang.lower()):
                return track
        return None

    def episode_url(self) -> str:
        return f"https://www.tiktok.com/shortdrama/episode/{self.drama_id or ''}/1"

    @classmethod
    def from_api(cls, raw: dict[str, Any], drama_id: int | None = None) -> "Episode":
        video = raw.get("video") or {}
        cla = video.get("claInfo") or {}
        tracks = tuple(CaptionTrack.from_api(c) for c in (cla.get("captionInfos") or []))
        return cls(
            episode_id=str(raw["id"]),
            drama_id=str(drama_id) if drama_id is not None else None,
            desc=raw.get("desc") or "",
            duration=int(video.get("duration") or 0),
            size=int(video.get("size") or 0),
            play_addr=video.get("playAddr") or "",
            download_addr=video.get("downloadAddr") or "",
            cover=str(video.get("originCover") or video.get("cover") or ""),
            captions=tracks,
        )


@dataclass(frozen=True)
class Drama:
    """A series card from the discovery feed (theme/drama_list)."""

    drama_id: str
    name: str
    num_videos: int = 0
    description: str = ""
    author_uid: str | None = None
    author_name: str = ""
    author_followers: int | None = None
    cover: str = ""
    label_hot: bool = False
    label_new: bool = False
    is_limited_free: bool = False
    total_duration: int = 0  # seconds
    num_watched: int = 0  # views
    themes: tuple[str, ...] = ()
    first_episode_item_id: str | None = None

    def episode_url(self) -> str:
        return f"https://www.tiktok.com/shortdrama/episode/{self.drama_id}/1"

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> "Drama":
        cover = (raw.get("cover") or {}).get("urlList") or []
        author = raw.get("author") or {}
        stats = author.get("statsV2") or author.get("stats") or {}
        followers = stats.get("followerCount")
        themes = tuple(t.get("tagVal") or t.get("name") or "" for t in (raw.get("themes") or []))
        return cls(
            drama_id=str(raw["dramaID"]),
            name=raw.get("dramaName") or "",
            num_videos=int(raw.get("numVideos") or 0),
            description=raw.get("description") or "",
            author_uid=str(raw["authorUID"]) if raw.get("authorUID") else None,
            author_name=author.get("nickname") or author.get("uniqueId") or "",
            author_followers=int(followers) if followers and str(followers).isdigit() else None,
            cover=next(iter(cover), ""),
            label_hot=bool(raw.get("labelHot")),
            label_new=bool(raw.get("labelNew")),
            is_limited_free=bool(raw.get("isLimitedFree")),
            total_duration=int(raw.get("totalDuration") or 0),
            num_watched=int(raw.get("numWatched") or 0),
            themes=themes,
            first_episode_item_id=str(raw["firstEpisodeItemID"]) if raw.get("firstEpisodeItemID") else None,
        )


@dataclass(frozen=True)
class Category:
    """One filter entry from filter/category_list."""

    category_id: str
    name: str
    filter_type: int  # 1 = "All ...", 2 = category, 3 = recent-days
    recent_days: int | None = None  # only for filter_type == 3

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> "Category":
        return cls(
            category_id=str(raw.get("categoryID") or "0"),
            name=raw.get("name") or "",
            filter_type=int(raw.get("categoryFilterType") or 0),
            recent_days=raw.get("recentDays"),
        )


@dataclass(frozen=True)
class CategoryGroup:
    """A row of filters on the shortdrama page (settings / characters / stories / releases)."""

    label: str
    categories: tuple[Category, ...] = field(default_factory=tuple)

    @classmethod
    def from_api(cls, raw: dict[str, Any]) -> "CategoryGroup":
        cats = [Category.from_api(c) for c in (raw.get("dramaCategories") or [])]
        label = "filters"
        for c in cats:
            if c.filter_type == 1:  # the "All ..." entry names its group
                label = c.name.removeprefix("All ").strip().lower() or "filters"
                break
        return cls(label=label, categories=tuple(cats))
