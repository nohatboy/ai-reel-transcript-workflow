# tiktok-drama

Free TikTok **ShortDrama** toolkit: series discovery (the shortdrama page's tabs
and filters), per-drama episode lists, and episode **video + caption** download —
no paid API, no watermarked scrapers. The browser session captured in a HAR file
is all the auth it needs.

Built from a verified reverse-engineering session (2026-10); every constraint
below was confirmed live against `www.tiktok.com`.

## How it works (the gotchas)

| Fact | Consequence |
|---|---|
| The three page APIs live under `www.tiktok.com/api/drama/*` | No scraping of rendered HTML needed |
| Stale URL signatures (`X-Bogus` & co) from the capture stay accepted | The client reuses the captured query as a template and only rewrites the feed parameters |
| Episode **videos** return 403 without the session cookie | Video requests send the captured `cookie` + `referer/origin https://www.tiktok.com/` |
| Caption **VTTs** are cookieless public URLs | Captions download free, no session |
| Persian captions don't exist (`isAutoGen`, original language `en` only; 11 language params tested) | Caption = auto-gen English; Persian translation stays in the downstream Kagi pipeline |
| TikTok is not directly reachable from the project's network | Proxy: `auto` probes `http://127.0.0.1:8118` and uses it when alive, else direct |

APIs used:

* `/api/drama/theme/drama_list/` — discovery feed. `themeType`: **10** = All,
  **7** = Rankings→Trending, **8** = Rankings→New releases, **9** = Latest
  (mapping extracted from the page JS). String cursor (`"1:21:20"`).
* `/api/drama/episode/item_list/` — episodes of one `dramaID`. Integer cursor.
* `/api/drama/filter/category_list/` — the filter rows (settings / characters /
  stories / releases with 7- and 30-day options).

Category IDs are matched against each drama's returned theme tag IDs locally.
TikTok's `tagIDList` parameter does not consistently apply filters across all
category rows.

## Install (into the project venv)

```bash
pip install -e D:/Projects2/ai-reel-transcript/tools/tiktok_drama
```

Exposes the `tiktok-drama` CLI command and the `tiktok_drama` importable package
(also runnable as `python -m tiktok_drama`).

## HAR capture

The client needs the HAR file captured from a logged-in
`https://www.tiktok.com/shortdrama` browsing session (DevTools → Network →
*Save all as HAR*). By default it picks the **newest non-empty `*.har` with
"tiktok" in the name** in the working directory; pass `--har` / `har_path=` to
pin one. When the cookies eventually expire, re-capture — nothing else changes.

## CLI

```bash
# filter rows of the page (category IDs)
tiktok-drama categories

# discovery tabs
tiktok-drama dramas --theme trending --limit 10
tiktok-drama dramas --theme latest --days 7 --json new_releases.json

# episodes of one drama
tiktok-drama episodes 7650448448873042952 --json eps.json

# bulk download: epNN.mp4 + epNN.en.srt (+ manifest.json)
tiktok-drama download 7650448448873042952 --eps 1-5 --workers 4
tiktok-drama download 7650448448873042952 --eps all --outdir drama_new/
```

Global flags: `--har PATH`, `--proxy auto|none|URL`.

## Library

```python
from tiktok_drama import TikTokDramaClient, Theme

client = TikTokDramaClient()  # auto-HAR, auto-proxy

# discovery
for drama in client.iter_dramas(theme=Theme.RANKING_TRENDING, max_pages=5):
    print(drama.drama_id, drama.name, drama.num_videos, drama.label_hot, drama.themes)

# episodes + downloads
eps = client.episodes(7650448448873042952)
report = client.download_drama(7650448448873042952, eps="1-3", outdir="out/")
print(report["videos_ok"], report["captions_ok"])

# fine-grained
ep = eps[0]
client.download_video(ep, "ep01.mp4")
client.download_caption(ep, "ep01.en.srt", lang="en", to_srt=True)
track = ep.caption("en")   # CaptionTrack | None (fa → None, see gotchas)
```

Errors: `TikTokDramaError` (network/retries exhausted), `APIError` (HTTP 4xx —
403 on video usually means the HAR session expired), `HarError` (capture
missing/unusable).

## Layout

```
src/tiktok_drama/
├── client.py     # TikTokDramaClient: discovery, episodes, downloads, retries
├── har.py        # HAR parsing: locate entries, cookies/headers/base params
├── models.py     # Drama, Episode, CaptionTrack, Category(Group) dataclasses
├── subtitles.py  # self-contained VTT → SRT (cue dedup, tag/entity cleanup)
└── cli.py        # argparse front-end (categories|dramas|episodes|download)
```
