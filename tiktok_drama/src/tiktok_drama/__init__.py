"""tiktok-drama — TikTok ShortDrama toolkit (free pipeline via HAR session cookies).

Capabilities (all verified live against the web APIs):

* Discovery tabs: All / Rankings-Trending / Rankings-New / Latest + category filters
* Per-drama episode lists (full pagination)
* Episode video download (session cookie required) + auto-gen English captions
  (cookieless) with VTT → SRT conversion
"""
from .client import APIError, Theme, TikTokDramaClient, TikTokDramaError, resolve_proxy
from .har import HarError, HarSource, find_har
from .models import CaptionTrack, Category, CategoryGroup, Drama, Episode
from .subtitles import vtt_to_srt

__version__ = "0.1.0"

__all__ = [
    "TikTokDramaClient", "TikTokDramaError", "APIError", "HarError", "HarSource",
    "Theme", "resolve_proxy", "find_har",
    "Drama", "Episode", "CaptionTrack", "Category", "CategoryGroup",
    "vtt_to_srt", "__version__",
]
