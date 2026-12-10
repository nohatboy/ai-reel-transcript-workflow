"""Deepgram subtitle worker: drains the dashboard's stt_jobs table.

Like the download worker: background, resumable, idempotent, polite. Unlike it,
jobs are network round-trips, so N threads run in parallel (Deepgram allows
~100 concurrent requests per account; multiple accounts add more headroom).

Job contract (table stt_jobs, UNIQUE(drama_id, ep_number, target)):
  target='fa'  — epNN.fa.srt. Self-contained: if the episode has no English
                 SRT yet, STT runs first (also writing en.srt + en.vtt), so a
                 caption-less episode is fully rescued.
  target='en'  — epNN.en.srt + epNN.en.vtt via nova-3 (caption-less episodes).

Every generated file must pass validation (timestamps, script, block count) or
the job fails with a reason. Auth/quota failures disable the account (dashboard
health row). Re-running the worker requeues 'running' jobs (crash recovery).
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .accounts import AccountError, claim_account, disable_account, now, set_health
from .client import DeepgramClient, DeepgramError
from .models import Transcript
from .srt import extract_last_srt, normalize_index_digits, parse_blocks, to_srt, to_vtt, validate

POLL_SECONDS = 3
SELFHEAL_SECONDS = 120  # auto-heal sweep cadence (missing fa subs → requeue)
THREADS = 12
STALE_SERVER_EXIT_CODE = 75
WORKER_LOCKED_EXIT_CODE = 76


def log(*parts: Any) -> None:
    # Persian text flows through here (deepseek error messages) — the Windows
    # charmap lesson: force UTF-8 or a pipe/redirect crashes the worker
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    print(f"[{now()}]", *parts, flush=True)


def claim_job(con: sqlite3.Connection) -> sqlite3.Row | None:
    """Atomically claim the oldest queued job (safe across threads and processes)."""
    row = con.execute("SELECT * FROM stt_jobs WHERE status = 'queued' ORDER BY job_id LIMIT 1").fetchone()
    if row is None:
        return None
    if con.execute(
        "UPDATE stt_jobs SET status = 'running', updated_at = ? WHERE job_id = ? AND status = 'queued'",
        (now(), row["job_id"]),
    ).rowcount != 1:
        return None  # someone else got it
    con.commit()
    return row


def finish_job(con: sqlite3.Connection, job: sqlite3.Row, status: str, error: str | None, srt_path: str | None = None) -> None:
    con.execute(
        "UPDATE stt_jobs SET status = ?, error = ?, srt_path = COALESCE(?, srt_path), updated_at = ? WHERE job_id = ?",
        (status, error, srt_path, now(), job["job_id"]),
    )
    con.commit()


def record_paths(con: sqlite3.Connection, drama_id: str, ep_number: int, **cols: str | None) -> None:
    if not cols:
        return
    sets = ", ".join(f"{k} = ?" for k in cols)
    con.execute(
        f"UPDATE videos SET {sets}, updated_at = ? WHERE drama_id = ? AND ep_number = ?",
        (*cols.values(), now(), drama_id, ep_number),
    )
    con.commit()


def rescue_no_caption(con: sqlite3.Connection, drama_id: str, ep_number: int) -> bool:
    """A previously caption-less episode now has its subtitles -> done.

    The episode cover is the drama-level cover.jpg (TikTok episode covers are
    identical to the series cover), so it's not part of the rescue condition.
    """
    v = con.execute(
        "SELECT status, mp4_path, srt_path, vtt_path FROM videos WHERE drama_id = ? AND ep_number = ?",
        (drama_id, ep_number),
    ).fetchone()
    if not v or v["status"] != "no_caption":
        return False
    if not all(v[c] and Path(v[c]).exists() for c in ("mp4_path", "srt_path", "vtt_path")):
        return False
    con.execute(
        "UPDATE videos SET status = 'done', needs_subtitle = 0, error = NULL, updated_at = ? "
        "WHERE drama_id = ? AND ep_number = ?",
        (now(), drama_id, ep_number),
    )
    recompute_drama_status(con, drama_id)
    log(f"rescued {drama_id} ep{ep_number:02d}: no_caption -> done (Deepgram subtitles)")
    return True


def recompute_drama_status(con: sqlite3.Connection, drama_id: str) -> None:
    """Drama status from the episodes — mirrors the download worker's helper.

    Called after a rescue so the library chip flips to «کامل» without waiting
    for the download worker to run again.
    """
    c = con.execute(
        "SELECT SUM(status IN ('queued', 'downloading')) AS pending, "
        "SUM(status = 'failed') AS failed, "
        "SUM(status = 'no_caption') AS no_caption, "
        "SUM(status = 'subtitled') AS subtitled "
        "FROM videos WHERE drama_id = ?",
        (drama_id,),
    ).fetchone()
    pending = c["pending"] or 0
    failed = c["failed"] or 0
    no_caption = c["no_caption"] or 0
    subtitled = c["subtitled"] or 0
    if pending:
        status = "downloading"
    elif failed or no_caption:
        status = "partial"
    elif subtitled:
        status = "subtitled"
    else:
        status = "done"
    con.execute("UPDATE dramas SET status = ?, updated_at = ? WHERE drama_id = ?", (status, now(), drama_id))
    con.commit()


class JobProcessor:
    """Runs one job end-to-end; failure modes raise DeepgramError with a usable message."""

    def __init__(self, con: sqlite3.Connection, job: sqlite3.Row):
        self.con, self.job = con, job
        self.drama_id, self.ep = job["drama_id"], job["ep_number"]
        row = con.execute("SELECT outdir FROM dramas WHERE drama_id = ?", (self.drama_id,)).fetchone()
        self.outdir = Path(row["outdir"]) if row and row["outdir"] else Path("downloads/dramas") / self.drama_id

    def _paths(self, lang: str) -> tuple[Path, Path]:
        return self.outdir / f"ep{self.ep:02d}.{lang}.srt", self.outdir / f"ep{self.ep:02d}.{lang}.vtt"

    def _record_en(self, srt_path: Path, vtt_path: Path) -> None:
        record_paths(self.con, self.drama_id, self.ep, srt_path=str(srt_path), vtt_path=str(vtt_path))
        rescue_no_caption(self.con, self.drama_id, self.ep)

    def _transcribe_to_en(self, client: DeepgramClient) -> str:
        """nova-3 on the episode mp4 -> validated en.srt + en.vtt, returns the SRT text."""
        mp4 = self.outdir / f"ep{self.ep:02d}.mp4"
        if not mp4.exists():
            raise DeepgramError(f"no video to transcribe: {mp4}")
        t = client.transcribe(mp4, lang="en")
        if not t.utterances:
            raise DeepgramError("STT produced no cues (silent or unrecognized audio)")
        en = to_srt(t)
        ok, why = validate(en, "en")
        if not ok:
            raise DeepgramError(f"en validation failed: {why}")
        srt_path, vtt_path = self._paths("en")
        srt_path.write_text(en, encoding="utf-8")
        vtt_path.write_text(to_vtt(t), encoding="utf-8")
        self._record_en(srt_path, vtt_path)
        return en

    def ensure_english(self, client: DeepgramClient) -> str:
        """The episode's English SRT text: reuse what exists, else run nova-3."""
        v = self.con.execute(
            "SELECT srt_path FROM videos WHERE drama_id = ? AND ep_number = ?",
            (self.drama_id, self.ep),
        ).fetchone()
        if v and v["srt_path"] and Path(v["srt_path"]).exists():
            return Path(v["srt_path"]).read_text(encoding="utf-8")
        srt_path, vtt_path = self._paths("en")
        if srt_path.exists():
            if vtt_path.exists():
                self._record_en(srt_path, vtt_path)
            return srt_path.read_text(encoding="utf-8")
        return self._transcribe_to_en(client)

    def _translate_method(self) -> str:
        """dramas.translate_method: 'kagi' (default) | 'auto' (DeepSeek)."""
        row = self.con.execute(
            "SELECT translate_method FROM dramas WHERE drama_id = ?", (self.drama_id,)
        ).fetchone()
        return row["translate_method"] if row and row["translate_method"] else "kagi"

    def _translate_fa(self, client: DeepgramClient, en_srt: str) -> tuple[str, str]:
        """The fa text per the series' translation method + WHICH engine made it.

        DEFAULT LADDER (operator, 2026-11-14): ai_gateway FIRST for every
        series — free gateways (apmix ~4M weighted tokens) can vanish any day,
        so burn them first and keep DeepSeek (daily-expiring browser token,
        flaky QC) as the fallback, then Think-Fast.
          gateway ladder fail -> per method: 'kagi' -> kagi -> think-fast;
                                 'auto' -> deepseek -> think-fast
        Returns (fa_text, engine) — engine recorded on videos.translated_by.
        """
        fa, engine = self._gateway_ladder(en_srt, "gateway-first default")
        if fa is not None:
            return fa, engine

        method = self._translate_method()
        if method == "kagi":
            try:
                from .kagi_translate import kagi_episode
                fa = kagi_episode(self.con, self.drama_id, self.ep, en_srt, self.outdir)
                log(f"job {self.job['job_id']} {self.drama_id} ep{self.ep:02d}: Kagi quality translation used")
                return normalize_index_digits(fa), "kagi"
            except Exception as exc:  # noqa: BLE001 — Kagi is an upgrade, Think-Fast still delivers
                log(f"job {self.job['job_id']} {self.drama_id} ep{self.ep:02d}: "
                    f"Kagi path unavailable ({str(exc)[:150]}) — Think-Fast fallback")
            return normalize_index_digits(extract_last_srt(client.translate_srt(en_srt))), "think-fast"

        # auto / deepseek (now the FALLBACK, not the default)
        from .deepseek_translate import DeepSeekUnavailable, deepseek_down, deepseek_episode, _mark_down
        down, why = deepseek_down()
        if down:
            raise DeepgramError(
                f"deepseek paused ({why}) — بقیه قسمت‌ها متوقف شد؛ «ادامه با روش دوم» را در تب زیرنویس‌ها بزن"
            )
        try:
            fa = deepseek_episode(self.con, self.drama_id, self.ep, en_srt)
            log(f"job {self.job['job_id']} {self.drama_id} ep{self.ep:02d}: DeepSeek translation used")
            return normalize_index_digits(fa), "deepseek"
        except DeepSeekUnavailable as exc:
            _mark_down(str(exc))
            fa, engine = self._gateway_ladder(en_srt, f"deepseek unavailable ({exc})")
            if fa is not None:
                return fa, engine
            raise DeepgramError(f"deepseek: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 — anything from the ds path stops the series
            _mark_down(repr(exc))
            fa, engine = self._gateway_ladder(en_srt, f"deepseek error ({repr(exc)[:100]})")
            if fa is not None:
                return fa, engine
            raise DeepgramError(f"deepseek: {exc!r}"[:400]) from exc

    def _gateway_ladder(self, en_srt: str, reason: str) -> tuple[str | None, str]:
        """ai_gateway provider ladder (translate_providers table). Returns
        (None, reason) when no provider succeeds — the caller decides whether
        to fall further back or fail loudly."""
        try:
            from ai_gateway import gate
        except ImportError:
            log(f"job {self.job['job_id']} {self.drama_id} ep{self.ep:02d}: ai_gateway not installed — skipping ladder")
            return None, reason
        try:
            fa, provider = gate.translate_srt(en_srt, self.con)
            log(f"job {self.job['job_id']} {self.drama_id} ep{self.ep:02d}: "
                f"ai_gateway translation used ({provider}) — {reason}")
            return normalize_index_digits(fa), f"ai_gateway:{provider}"
        except Exception as exc:  # noqa: BLE001 — ladder exhausted, caller continues
            log(f"job {self.job['job_id']} {self.drama_id} ep{self.ep:02d}: "
                f"ai_gateway ladder exhausted ({str(exc)[:150]})")
            return None, reason

    def _gateway_or_thinkfast(self, client: DeepgramClient, en_srt: str) -> tuple[str, str]:
        fa, engine = self._gateway_ladder(en_srt, "kagi unavailable")
        if fa is not None:
            return fa, engine
        return normalize_index_digits(extract_last_srt(client.translate_srt(en_srt))), "think-fast"

    def run(self) -> None:
        job = self.job
        account = claim_account(self.con)
        self.con.execute(
            "UPDATE stt_jobs SET account_id = ?, updated_at = ? WHERE job_id = ?",
            (account["account_id"], now(), job["job_id"]),
        )
        self.con.commit()
        client = DeepgramClient(account["api_key"])
        try:
            en_srt = self.ensure_english(client)
            if job["target"] == "en":
                finish_job(self.con, job, "done", None, str(self._paths("en")[0]))
            else:
                fa, engine = self._translate_fa(client, en_srt)
                fa = normalize_index_digits(fa)
                ok, why = validate(fa, "fa", expect_blocks=len(parse_blocks(en_srt)))
                if not ok:
                    raise DeepgramError(f"fa validation failed: {why}")
                fa_path, _ = self._paths("fa")
                if fa_path.exists():
                    # a re-translation overwrites — keep the previous file
                    # (str concat, NOT with_suffix: ep01.fa.srt → ep01.fa.srt.bak)
                    shutil.copy2(fa_path, Path(str(fa_path) + ".bak"))
                fa_path.write_text(fa, encoding="utf-8")
                record_paths(
                    self.con, self.drama_id, self.ep,
                    fa_srt_path=str(fa_path), translated_by=engine,
                )
                finish_job(self.con, job, "done", None, str(fa_path))
            set_health(self.con, "deepgram", "ok")
            log(f"job {job['job_id']} {self.drama_id} ep{self.ep:02d} {job['target']}: done")
        except DeepgramError as exc:
            reason = str(exc)
            if "auth failed" in reason or "402" in reason or "quota" in reason.lower():
                disable_account(self.con, account["account_id"], reason)
            else:
                set_health(self.con, "deepgram", "error: " + reason[:200])
            finish_job(self.con, job, "failed", reason[:500])
            log(f"job {job['job_id']} {self.drama_id} ep{self.ep:02d} {job['target']}: FAILED {reason}")
        except Exception as exc:  # noqa: BLE001 — one bad job must not kill the pool
            finish_job(self.con, job, "failed", f"unexpected: {exc!r}"[:500])
            log(f"job {job['job_id']}: unexpected failure {exc!r}")


def selfheal_missing_fa(con: sqlite3.Connection, cap: int = 5) -> int:
    """AUTO-HEAL (operator request 2026-11-18): find episodes whose mp4 is
    downloaded but the Persian SRT never landed (a failed/lost translation
    that nothing requeues) and enqueue a fa job for them — capped per pass so
    a bad series cannot flood the ladder. Needs_subtitle=0 gaps included:
    the flag is not trusted, the FILE is the truth."""
    rows = con.execute(
        "SELECT v.drama_id, v.ep_number FROM videos v "
        "WHERE v.mp4_path IS NOT NULL AND (v.fa_srt_path IS NULL OR v.fa_srt_path = '') "
        "AND v.status != 'error' "
        "AND NOT EXISTS (SELECT 1 FROM stt_jobs j WHERE j.drama_id = v.drama_id "
        "  AND j.ep_number = v.ep_number AND j.target = 'fa' AND j.status IN ('queued','running')) "
        "LIMIT ?",
        (cap,),
    ).fetchall()
    n = 0
    for r in rows:
        # upsert: a FAILED job row exists for most gaps (UNIQUE drama/ep/target)
        con.execute(
            "UPDATE stt_jobs SET status = 'queued', error = NULL, updated_at = ? "
            "WHERE drama_id = ? AND ep_number = ? AND target = 'fa' AND status = 'failed'",
            (now(), r["drama_id"], r["ep_number"]),
        )
        n += 1
        log(f"self-heal: enqueued fa translation {r['drama_id'][-6:]} ep{r['ep_number']:02d}")
    return n


def worker_loop(db_path: str | Path, stop: threading.Event, worker_id: int) -> None:
    con = sqlite3.connect(f"file:{Path(db_path)}", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    con.isolation_level = None
    while not stop.is_set():
        job = claim_job(con)
        if job is None:
            global_last = getattr(worker_loop, "_last_selfheal", 0)
            if time.time() - global_last > SELFHEAL_SECONDS:
                worker_loop._last_selfheal = time.time()
                try:
                    selfheal_missing_fa(con)
                except Exception as exc:  # noqa: BLE001
                    log(f"self-heal sweep error: {exc!r}")
            time.sleep(POLL_SECONDS)
            continue
        try:
            JobProcessor(con, job).run()
        except AccountError as exc:
            set_health(con, "deepgram", f"no account: {exc}")
            finish_job(con, job, "failed", str(exc))
            log(f"worker {worker_id}: {exc}")
            time.sleep(15)
        except Exception as exc:  # noqa: BLE001
            finish_job(con, job, "failed", f"unexpected: {exc!r}"[:500])
            log(f"worker {worker_id}: job {job['job_id']} crashed: {exc!r}")
    con.close()


def main() -> int:
    def acquire_os_lock(lock_path: Path):
        """Single-instance guard across Next's double instrumentation contexts.

        msvcrt byte-range lock on a lock file: the OS holds it for the process
        lifetime and releases it on death — no staleness logic to get wrong.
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

    def server_gone(con: sqlite3.Connection, max_age_s: float = 90.0) -> bool:
        """True when the dashboard's liveness heartbeat went stale.

        Killed dev servers leave their spawned workers running on Windows and
        the orphans contend for sqlite write locks. A missing key means an
        older dashboard — never kill on that.
        """
        row = con.execute("SELECT value FROM health WHERE key = 'server'").fetchone()
        if row is None:
            return False
        try:
            written = datetime.fromisoformat(str(row["value"]).replace("Z", "+00:00"))
            return (datetime.now(timezone.utc) - written).total_seconds() > max_age_s
        except Exception:  # noqa: BLE001 — a malformed stamp must not kill the pool
            return False

    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, type=Path, help="dashboard SQLite file")
    ap.add_argument("--threads", type=int, default=THREADS)
    ap.add_argument("--idle-exit", type=int, default=0, help="exit after N consecutive idle polls (0 = forever)")
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}", uri=True, timeout=30)
    con.row_factory = sqlite3.Row
    con.isolation_level = None
    lock_handle = acquire_os_lock(Path(args.db).parent / ".deepgram_stt_worker.lock")
    if lock_handle is None:
        con.close()
        log("another deepgram worker instance is alive — exiting")
        return WORKER_LOCKED_EXIT_CODE
    # crash recovery — runs AFTER the single-instance lock so a loser process
    # waiting on the lock never resets rows the live winner is mid-job on (bug-hunt H1)
    con.execute("UPDATE stt_jobs SET status = 'queued' WHERE status = 'running'")
    con.commit()
    con.close()

    log(f"deepgram worker started (db={args.db}, threads={args.threads})")
    stop = threading.Event()
    threads = [
        threading.Thread(target=worker_loop, args=(args.db, stop, i), daemon=True)
        for i in range(args.threads)
    ]
    for t in threads:
        t.start()

    idle = 0
    stale_server = False
    while not stop.is_set():
        time.sleep(POLL_SECONDS)
        con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=30)
        con.row_factory = sqlite3.Row
        if server_gone(con):
            con.close()
            log("dashboard heartbeat stale — orphaned worker exiting")
            stale_server = True
            break
        pending = con.execute(
            "SELECT COUNT(*) AS n FROM stt_jobs WHERE status IN ('queued', 'running')"
        ).fetchone()["n"]
        con.close()
        if pending == 0:
            idle += 1
            if args.idle_exit and idle >= args.idle_exit:
                break
        else:
            idle = 0
    stop.set()
    for t in threads:
        t.join(timeout=10)
    log("deepgram worker exiting")
    return STALE_SERVER_EXIT_CODE if stale_server else 0


if __name__ == "__main__":
    raise SystemExit(main())
