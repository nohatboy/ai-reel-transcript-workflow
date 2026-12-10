"""Resumable background download queue for the dashboard.

State lives entirely in the dashboard's SQLite DB (``dramas``/``videos``
tables), so the queue survives crashes and reboots: on start, rows stuck in
'downloading' older than STALE_SECONDS are re-queued; claims are atomic
single-statement UPDATEs, so extra worker instances can never double-download.

Usage (spawned by the dashboard's instrumentation.ts, also runnable by hand):
    python -m tiktok_drama.worker --db <ghesseh.db> --out <downloads/dramas> \
        [--schema <schema.sql>] [--idle-exit N]
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .client import TikTokDramaClient
from .models import Episode

POLL_SECONDS = 3
POLITE_DELAY = 3.0  # seconds between video downloads — single session, don't poke the API
PARALLEL_DOWNLOADS = 6  # CDN mp4 fetches run concurrently (each connection is throttled ~0.3-1 MB/s)
SUBTITLE_DELAY = 1.0  # captions are plain CDN fetches; the subtitle phase should feel instant
LANG = "en"


def set_health(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO health (key, value, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
        (key, value, now()),
    )


def is_paused(con: sqlite3.Connection) -> bool:
    row = con.execute("SELECT value FROM health WHERE key = 'paused'").fetchone()
    return bool(row and row["value"] == "1")


def server_gone(con: sqlite3.Connection, max_age_s: float = 90.0) -> bool:
    """True when the dashboard's liveness heartbeat went stale.

    Killed dev servers leave their spawned workers running on Windows, and the
    orphans pile up across restarts (contending for sqlite write locks). The
    dashboard writes health['server'] every 30s; when it stops, so do we. A
    missing key means an older dashboard — never kill on that.
    """
    row = con.execute("SELECT value FROM health WHERE key = 'server'").fetchone()
    if row is None:
        return False
    try:
        written = datetime.fromisoformat(str(row["value"]).replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - written).total_seconds() > max_age_s
    except Exception:  # noqa: BLE001 — a malformed stamp must not kill the queue
        return False


LOCK_KEY = "worker_lock:tiktok"


def acquire_os_lock(lock_path: Path):
    """Single-instance guard across Next's double instrumentation contexts.

    msvcrt byte-range lock on a lock file: the OS holds it for the process
    lifetime and releases it on death, so there is no staleness logic to get
    wrong (a DB-row lock with a freshness stamp raced and let duplicates live).
    Returns the open handle to keep the lock alive, or None when taken.
    """
    import msvcrt  # noqa: PLC0415 — this project only runs on Windows

    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "a+b")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        return f
    except OSError:
        f.close()
        return None


def has_stt_jobs_table(con: sqlite3.Connection) -> bool:
    return con.execute(
        "SELECT COUNT(*) AS n FROM sqlite_master WHERE type = 'table' AND name = 'stt_jobs'"
    ).fetchone()["n"] > 0


def enqueue_fa_job(con: sqlite3.Connection, drama_id: str, ep_number: int) -> None:
    """Hand the episode to the Deepgram worker (Persian subtitle via STT/LLM).

    Skipped silently when the stt_jobs table is absent (worker running against a
    bare schema) — the dashboard can enqueue the same jobs itself.
    """
    if not has_stt_jobs_table(con):
        return
    con.execute(
        "INSERT OR IGNORE INTO stt_jobs (drama_id, ep_number, target, status, created_at, updated_at) "
        "VALUES (?, ?, 'fa', 'queued', ?, ?)",
        (drama_id, ep_number, now(), now()),
    )
    con.commit()


def recompute_drama_status(con: sqlite3.Connection, drama_id: str) -> str:
    """Drama status straight from the episodes — a Deepgram rescue can outdate the column.

    Active states ('queued'/'downloading'/'cancelled') are caller-owned; this
    only runs when a drama's work is settling.
    """
    c = con.execute(
        "SELECT SUM(status IN ('queued', 'downloading')) AS pending, "
        "SUM(status = 'failed') AS failed, "
        "SUM(status = 'no_caption') AS no_caption, "
        "SUM(status = 'cancelled') AS cancelled, "
        "SUM(status = 'subtitled') AS subtitled "
        "FROM videos WHERE drama_id = ?",
        (drama_id,),
    ).fetchone()
    pending = c["pending"] or 0
    failed = c["failed"] or 0
    no_caption = c["no_caption"] or 0
    cancelled = c["cancelled"] or 0
    subtitled = c["subtitled"] or 0
    if pending:
        status = "downloading"
    elif cancelled:
        status = "cancelled"
    elif failed or no_caption:
        status = "partial"
    elif subtitled:
        status = "subtitled"
    else:
        status = "done"
    con.execute("UPDATE dramas SET status = ?, updated_at = ? WHERE drama_id = ?", (status, now(), drama_id))
    con.commit()
    return status


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def log(*parts: Any) -> None:
    print(f"[{now()}]", *parts, flush=True)


def on_disk(p: Path) -> str | None:
    """Path as a string when the file really exists, else None — for DB path columns."""
    return str(p) if p.exists() and p.stat().st_size > 0 else None


def requeue_inflight(con: sqlite3.Connection) -> None:
    """Crash recovery: at startup every in-flight row is debris — requeue it.

    Safe because instances are guarded per dashboard process (instrumentation);
    if two workers ever do overlap, the extra download is wasted work only —
    atomic claims keep the DB consistent.
    """
    con.execute("UPDATE videos SET status = 'queued', updated_at = ? WHERE status = 'downloading'", (now(),))
    con.execute("UPDATE dramas SET status = 'queued', updated_at = ? WHERE status = 'downloading'", (now(),))
    con.commit()


def register_episodes(con: sqlite3.Connection, drama_id: str, outdir: Path, eps: list[Episode]) -> None:
    con.execute("BEGIN IMMEDIATE")
    try:
        for i, ep in enumerate(eps, 1):
            con.execute(
                "INSERT OR IGNORE INTO videos (drama_id, ep_number, episode_id, title, duration_sec, size_bytes, "
                "needs_subtitle, tiktok_url, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (drama_id, i, ep.episode_id, ep.desc, ep.duration, ep.size,
                 0 if ep.caption(LANG) else 1,
                 f"https://www.tiktok.com/shortdrama/episode/{drama_id}/{i}", now()),
            )
        con.execute(
            "UPDATE dramas SET status = 'downloading', num_videos = (SELECT COUNT(*) FROM videos WHERE drama_id = ?), "
            "outdir = ?, updated_at = ? WHERE drama_id = ?",
            (drama_id, str(outdir), now(), drama_id),
        )
        con.commit()
    except Exception:
        con.execute("ROLLBACK")
        raise


class TikTokDramaClientError(RuntimeError):
    pass


def _download_parts(client: TikTokDramaClient, ep: Episode, mp4: Path, srt: Path, vtt: Path,
                    subtitle_mode: bool, no_caption: bool) -> None:
    """The NETWORK-only part of one episode, safe to run in a thread: fetch the
    mp4 (when needed) and the caption track. DB updates stay on the main thread."""
    if subtitle_mode:
        if no_caption:
            if not (mp4.exists() and mp4.stat().st_size > 0):
                client.download_video(ep, mp4)
            return
        if not (srt.exists() and srt.stat().st_size > 0 and vtt.exists() and vtt.stat().st_size > 0):
            client.download_caption(ep, srt, lang=LANG, to_srt=True, raw_dest=vtt)
        return
    if not (mp4.exists() and mp4.stat().st_size > 0):
        client.download_video(ep, mp4)
    if not no_caption and not (srt.exists() and srt.stat().st_size > 0 and vtt.exists() and vtt.stat().st_size > 0):
        client.download_caption(ep, srt, lang=LANG, to_srt=True, raw_dest=vtt)


def work_one_drama(con: sqlite3.Connection, client: TikTokDramaClient, row: sqlite3.Row, out_root: Path) -> None:
    drama_id = row["drama_id"]
    outdir = (Path(row["outdir"]) if row["outdir"] else out_root / drama_id).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    fresh = list(client.iter_episodes(drama_id))
    register_episodes(con, drama_id, outdir, fresh)
    by_id = {e.episode_id: e for e in fresh}
    # 'subtitles' (default): captions + Persian translation only, no video bytes.
    # 'videos': the user asked for the mp4s — download whatever is missing.
    subtitle_mode = (row["download_mode"] or "subtitles") != "videos"

    # drama-level cover -> cover.jpg (served locally by /api/cover/<id>; TikTok's
    # per-episode covers are identical to it, so no per-episode jpg is downloaded)
    if row["cover_url"] and not (outdir / "cover.jpg").exists():
        try:
            r = client.session.get(row["cover_url"], headers={"user-agent": "Mozilla/5.0", "referer": "https://www.tiktok.com/"},
                                   proxies=client.proxies, timeout=60)
            if r.status_code == 200 and len(r.content) > 100:
                (outdir / "cover.jpg").write_bytes(r.content)
                con.execute("UPDATE dramas SET cover_path = ?, updated_at = ? WHERE drama_id = ?",
                            (str(outdir / "cover.jpg"), now(), drama_id))
                con.commit()
                log(f"drama {drama_id}: cover saved")
        except Exception as exc:  # noqa: BLE001 — cover is cosmetic, never block the queue
            log(f"drama {drama_id}: cover skipped ({exc})")
    pool = ThreadPoolExecutor(max_workers=PARALLEL_DOWNLOADS)
    inflight: dict = {}
    while True:
        # refill: claim more queued rows while download slots are free — the
        # slow part (mp4 from the CDN) runs in parallel, 3× the single-connection
        # rate; DB writes stay on this thread
        while len(inflight) < PARALLEL_DOWNLOADS:
            v = con.execute(
                "SELECT * FROM videos WHERE drama_id = ? AND status = 'queued' ORDER BY ep_number LIMIT 1",
                (drama_id,),
            ).fetchone()
            if v is None:
                break
            ep = by_id.get(v["episode_id"])
            if ep is None:
                # TikTok removed/replaced this episode id. If the fresh list has an
                # id we don't know yet, it's the replacement — adopt it and retry
                # (positions 1..N map to ep_number 1..N, so this row keeps its slot).
                orphan = next(
                    (
                        e
                        for e in by_id.values()
                        if not con.execute(
                            "SELECT 1 FROM videos WHERE drama_id = ? AND episode_id = ?",
                            (drama_id, e.episode_id),
                        ).fetchone()
                    ),
                    None,
                )
                if orphan is not None:
                    con.execute(
                        "UPDATE videos SET episode_id = ?, title = ?, status = 'queued', error = NULL, "
                        "updated_at = ? WHERE drama_id = ? AND ep_number = ?",
                        (orphan.episode_id, orphan.desc, now(), drama_id, v["ep_number"]),
                    )
                    con.commit()
                    log(f"drama {drama_id} ep{v['ep_number']:02d}: episode id replaced on TikTok — rebound, retrying")
                    continue
                con.execute(
                    "UPDATE videos SET status = 'failed', error = 'episode no longer in list', updated_at = ? "
                    "WHERE drama_id = ? AND ep_number = ?",
                    (now(), drama_id, v["ep_number"]),
                )
                con.commit()
                continue
            # atomic claim: a competing worker instance's UPDATE matches 0 rows and skips
            claimed = con.execute(
                "UPDATE videos SET status = 'downloading', updated_at = ? "
                "WHERE drama_id = ? AND ep_number = ? AND status = 'queued'",
                (now(), drama_id, v["ep_number"]),
            ).rowcount
            if claimed == 0:
                continue
            num = v["ep_number"]
            mp4 = outdir / f"ep{num:02d}.mp4"
            vtt = outdir / f"ep{num:02d}.{LANG}.vtt"
            srt = outdir / f"ep{num:02d}.{LANG}.srt"
            cover = outdir / "cover.jpg"  # shared with every episode (TikTok eps share the series cover)
            what = "subtitles" if subtitle_mode else "video"
            no_caption = ep.caption(LANG) is None
            log(f"drama {drama_id} ep{num:02d}: fetching {what}…")
            fut = pool.submit(_download_parts, client, ep, mp4, srt, vtt, subtitle_mode, no_caption)
            inflight[fut] = {
                "num": num, "mp4": mp4, "srt": srt, "vtt": vtt, "cover": cover,
                "subtitle_mode": subtitle_mode, "no_caption": no_caption,
                "fa_needed": not v["fa_srt_path"],
            }
        if not inflight:
            break
        done_futs, _ = wait(list(inflight), return_when=FIRST_COMPLETED)
        for fut in done_futs:
            info = inflight.pop(fut)
            num, mp4, srt, vtt, cover = info["num"], info["mp4"], info["srt"], info["vtt"], info["cover"]
            try:
                fut.result()  # network errors surface here
                if info["subtitle_mode"]:
                    if info["no_caption"]:
                        con.execute(
                            "UPDATE videos SET status = 'no_caption', error = ?, mp4_path = ?, srt_path = NULL, "
                            "vtt_path = NULL, updated_at = ? WHERE drama_id = ? AND ep_number = ?",
                            (f"no {LANG} caption track on TikTok — video saved for Deepgram STT",
                             on_disk(mp4), now(), drama_id, num),
                        )
                        enqueue_fa_job(con, drama_id, num)
                    else:
                        con.execute(
                            "UPDATE videos SET status = 'subtitled', srt_path = ?, vtt_path = ?, needs_subtitle = 0, "
                            "error = NULL, updated_at = ? WHERE drama_id = ? AND ep_number = ?",
                            (str(srt), str(vtt), now(), drama_id, num),
                        )
                        enqueue_fa_job(con, drama_id, num)
                    set_health(con, "har", "ok")
                    log(f"drama {drama_id} ep{num:02d}: subtitles phase done")
                else:
                    if info["no_caption"]:
                        con.execute(
                            "UPDATE videos SET status = 'no_caption', error = ?, mp4_path = ?, srt_path = NULL, "
                            "vtt_path = NULL, updated_at = ? WHERE drama_id = ? AND ep_number = ?",
                            (f"no {LANG} caption track on TikTok — transcribing the video with Deepgram",
                             on_disk(mp4), now(), drama_id, num),
                        )
                        enqueue_fa_job(con, drama_id, num)
                        log(f"drama {drama_id} ep{num:02d}: video saved — STT rescue queued")
                    else:
                        con.execute(
                            "UPDATE videos SET status = 'done', mp4_path = ?, srt_path = ?, vtt_path = ?, "
                            "cover_path = ?, error = NULL, updated_at = ? WHERE drama_id = ? AND ep_number = ?",
                            (str(mp4), str(srt), str(vtt), on_disk(cover), now(), drama_id, num),
                        )
                        if info["fa_needed"]:
                            enqueue_fa_job(con, drama_id, num)
                        set_health(con, "har", "ok")
                        log(f"drama {drama_id} ep{num:02d}: done")
            except Exception as exc:  # noqa: BLE001 — one bad episode must not kill the queue
                # record whatever actually landed on disk, so retries skip it and the
                # dashboard keeps showing the episode instead of silently dropping it
                con.execute(
                    "UPDATE videos SET status = 'failed', error = ?, mp4_path = ?, srt_path = ?, "
                    "vtt_path = ?, cover_path = ?, updated_at = ? WHERE drama_id = ? AND ep_number = ?",
                    (str(exc)[:500], on_disk(mp4), on_disk(srt), on_disk(vtt), on_disk(cover),
                     now(), drama_id, num),
                )
                if "403" in str(exc):
                    set_health(con, "har", "expired")
                log(f"drama {drama_id} ep{num:02d}: FAILED {exc}")
        con.commit()
        if inflight:
            time.sleep(SUBTITLE_DELAY if subtitle_mode else POLITE_DELAY)
    pool.shutdown(wait=False)
    status = recompute_drama_status(con, drama_id)
    log(f"drama {drama_id}: {status}")


def main() -> int:
    # Windows piped stdout/stderr defaults to the ANSI codepage (cp1252) — one
    # non-cp1252 char inside log() (TikTok error bodies embed r.text) used to
    # wedge the whole download queue with UnicodeEncodeError. Same guard cli.py
    # already applies; the two sibling workers have it too (bug-hunt H7).
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower() not in ("utf-8", "utf8"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, type=Path, help="dashboard SQLite file")
    ap.add_argument("--out", required=True, type=Path, help="root folder for per-series folders")
    ap.add_argument("--schema", type=Path, help="optional schema.sql to bootstrap")
    ap.add_argument("--idle-exit", type=int, default=0, help="exit after N consecutive idle polls (0 = run forever)")
    args = ap.parse_args()

    con = sqlite3.connect(args.db, timeout=30)
    con.row_factory = sqlite3.Row
    con.isolation_level = None  # autocommit — single-statement claims are atomic
    con.execute("PRAGMA journal_mode=WAL")
    if args.schema and args.schema.exists():
        con.executescript(args.schema.read_text(encoding="utf-8"))
    args.out.mkdir(parents=True, exist_ok=True)

    client = TikTokDramaClient()
    lock_handle = acquire_os_lock(args.out.parent / ".tiktok_drama_worker.lock")
    if lock_handle is None:
        log("another tiktok worker instance is alive — exiting")
        return 0
    log(f"worker started (db={args.db}, out={args.out})")
    # crash recovery — runs AFTER the single-instance lock so a loser process
    # waiting on the lock never resets items the live winner is mid-download on (bug-hunt H1)
    requeue_inflight(con)
    idle = 0
    while True:
        if is_paused(con):
            time.sleep(POLL_SECONDS)
            continue
        if server_gone(con):
            log("dashboard heartbeat stale — orphaned worker exiting")
            return 0
        row = con.execute(
            "SELECT * FROM dramas WHERE status IN ('queued', 'downloading') "
            "OR EXISTS (SELECT 1 FROM videos v WHERE v.drama_id = dramas.drama_id AND v.status IN ('queued', 'downloading')) "
            "ORDER BY created_at LIMIT 1"
        ).fetchone()
        if row is None:
            idle += 1
            if args.idle_exit and idle >= args.idle_exit:
                log("queue empty — exiting")
                return 0
            time.sleep(POLL_SECONDS)
            continue
        idle = 0
        try:
            work_one_drama(con, client, row, args.out)
        except Exception as exc:  # noqa: BLE001 — a network failure must not kill the queue
            log(f"drama {row['drama_id']}: attempt failed, will retry next poll: {exc}")
            # the proxy is probed once at startup — if it was down then, the
            # client went direct and every request gets refused; rebuild it so
            # a proxy that came up later is actually picked up
            if "connection" in str(exc).lower() or "proxy" in str(exc).lower():
                try:
                    client = TikTokDramaClient()
                    log("client rebuilt — re-probed the proxy")
                except Exception as exc2:  # noqa: BLE001
                    log(f"client rebuild failed: {exc2}")
            time.sleep(POLL_SECONDS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
