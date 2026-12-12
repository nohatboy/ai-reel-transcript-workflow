"""CLI for tiktok-drama (``tiktok-drama …`` / ``python -m tiktok_drama …``)."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .client import TikTokDramaClient, Theme
from .models import Category, CategoryGroup, Drama, Episode


def _client(args: argparse.Namespace) -> TikTokDramaClient:
    return TikTokDramaClient(har_path=args.har, proxy=args.proxy)


def _echo(args: argparse.Namespace, *values) -> None:
    """Human-readable output; goes to stderr when stdout carries the JSON dump."""
    print(*values, file=sys.stderr if args.json == "-" else sys.stdout)


def _dump(args: argparse.Namespace, payload) -> None:
    if args.json:
        text = json.dumps(payload, ensure_ascii=False, indent=1)
        if args.json == "-":
            print(text)
        else:
            Path(args.json).write_text(text, encoding="utf-8")
            print(f"json -> {args.json}")


def cmd_categories(args: argparse.Namespace) -> int:
    client = _client(args)
    groups = client.categories()
    for group in groups:
        _echo(args, f"\n[{group.label}]")
        line = "  "
        for cat in group.categories:
            entry = cat.name if cat.filter_type == 1 else f"{cat.name}({cat.category_id})"
            if cat.filter_type == 3:
                entry = f"{cat.name}(days={cat.recent_days})"
            line += entry + "  "
            if len(line) > 100:
                _echo(args, line.rstrip())
                line = "  "
        if line.strip():
            _echo(args, line.rstrip())
    _dump(args, {"groups": [client.to_dict(g) for g in groups]})
    return 0


def cmd_dramas(args: argparse.Namespace) -> int:
    client = _client(args)
    theme = Theme.from_name(args.theme)
    tag_ids = args.tags.split(",") if args.tags else ()
    if args.cursor is not None:
        # single feed page (dashboard infinite scroll): the limit IS the page size
        dramas, next_cursor = client.dramas_page(theme=theme, tag_ids=tag_ids,
                                                 date_type=args.days, cursor=args.cursor,
                                                 page_size=args.limit or args.page_size)
    else:
        dramas = client.dramas(theme=theme, tag_ids=tag_ids, date_type=args.days,
                               page_size=args.page_size, max_pages=args.pages)
        if args.limit:
            dramas = dramas[: args.limit]
        next_cursor = None
    for i, d in enumerate(dramas, 1):
        tags = " ".join(t for t in ("HOT" if d.label_hot else "", "NEW" if d.label_new else "") if t)
        tags = f" [{tags}]" if tags else ""
        _echo(args, f"{i:3d}. {d.drama_id}  {d.name}{tags}  eps={d.num_videos} views={d.num_watched:,}")
    payload = {"count": len(dramas), "dramas": [client.to_dict(d) for d in dramas]}
    if next_cursor is not None:
        payload["next_cursor"] = next_cursor
    _dump(args, payload)
    return 0


def cmd_episodes(args: argparse.Namespace) -> int:
    client = _client(args)
    eps = client.episodes(args.drama_id, max_pages=args.pages)
    _echo(args, f"drama {args.drama_id}: {len(eps)} episodes")
    for i, ep in enumerate(eps, 1):
        langs = ",".join(t.language_code for t in ep.captions) or "-"
        _echo(args, f"{i:3d}. id={ep.episode_id} dur={ep.duration}s size={ep.size / 1e6:.1f}MB "
              f"captions={langs}  {ep.desc[:60]}")
    _dump(args, {"drama_id": args.drama_id, "count": len(eps),
                 "episodes": [client.to_dict(e) for e in eps]})
    return 0


def cmd_download(args: argparse.Namespace) -> int:
    client = _client(args)
    report = client.download_drama(args.drama_id, outdir=args.outdir, eps=args.eps,
                                   workers=args.workers, lang=args.lang, srt=not args.vtt)
    print(f"\ndownloaded to {report['outdir']}: videos {report['videos_ok']}/{report['total']}, "
          f"captions {report['captions_ok']}/{report['total']}")
    for r in report["results"]:
        v = r["video"] if isinstance(r["video"], int) else r["video"]
        c = r["caption"] if isinstance(r["caption"], int) else (r["caption"] or "no caption")
        print(f"  ep{r['episode']:02d} id={r['id']} video={v} caption={c}")
    print(f"manifest -> {report['manifest']}")
    # Missing captions on some episodes (TikTok has no caption track for them)
    # must not fail the whole download — videos are the essential payload.
    return 0 if report["videos_ok"] == report["total"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tiktok-drama",
        description="TikTok ShortDrama toolkit — discovery, episode lists, video + caption download "
                    "(session cookies from a HAR capture).")
    parser.add_argument("--har", help="path to the TikTok HAR capture (default: newest *.har with 'tiktok' in the name)")
    parser.add_argument("--proxy", default="auto",
                        help="'auto' (probe 127.0.0.1:8118), 'none', or an explicit proxy URL (default: auto)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("categories", help="list the page's filter categories")
    p.add_argument("--json", help="also dump JSON to this path")
    p.set_defaults(func=cmd_categories)

    p = sub.add_parser("dramas", help="list series from a discovery tab")
    p.add_argument("--theme", default="all", help="all | trending | new | latest (default: all)")
    p.add_argument("--tags", default="", help="comma-joined categoryIDs from `categories` (All tab only)")
    p.add_argument("--days", type=int, default=None, choices=(7, 30), help="releases of the last N days (All tab only)")
    p.add_argument("--limit", type=int, default=0, help="stop after N series")
    p.add_argument("--cursor", default=None,
                   help="fetch ONE feed page at this cursor (dump gains next_cursor; '' = end)")
    p.add_argument("--page-size", type=int, default=20)
    p.add_argument("--pages", type=int, default=10, help="max pages to follow")
    p.add_argument("--json", help="also dump JSON to this path")
    p.set_defaults(func=cmd_dramas)

    p = sub.add_parser("episodes", help="list a drama's episodes")
    p.add_argument("drama_id")
    p.add_argument("--pages", type=int, default=10, help="max pages to follow")
    p.add_argument("--json", help="also dump JSON to this path")
    p.set_defaults(func=cmd_episodes)

    p = sub.add_parser("download", help="bulk-download episodes as epNN.mp4 + epNN.en.srt")
    p.add_argument("drama_id")
    p.add_argument("--eps", default="all", help='"all" or a spec like "3,5-9" (default: all)')
    p.add_argument("--outdir", default=None, help="output dir (default: drama_<id>/)")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--lang", default="en", help="caption language (default: en)")
    p.add_argument("--vtt", action="store_true", help="keep WebVTT instead of converting to SRT")
    p.set_defaults(func=cmd_download)

    return parser


def main(argv: list[str] | None = None) -> int:
    # On Windows a piped stdout/stderr defaults to the ANSI codepage (cp1252),
    # so non-Latin titles crash the JSON dump with UnicodeEncodeError. Dumps
    # are UTF-8 (and callers like the dashboard decode us as UTF-8), so pin
    # both streams to UTF-8 when the process encoding differs.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower() not in ("utf-8", "utf8"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except (Exception,) as exc:  # noqa: BLE001 — single CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
