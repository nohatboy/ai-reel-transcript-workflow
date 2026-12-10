"""Persian-subtitle an EXTERNAL series folder of mp4s that has no subtitles:
Deepgram nova-3 STT (en) → Kagi quality translate (chunked + per-series glossary)
→ epNN.fa.srt written next to each video. Resumable — finished steps are skipped.

Usage:
    python external_series.py <folder>                # full run (STT + translate)
    python external_series.py <folder> --limit 1      # first episode only (smoke test)
    python external_series.py <folder> --skip-stt     # en files already exist
"""
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "deepgram_stt" / "src"))
sys.path.insert(0, str(ROOT / "tools" / "tiktok_drama" / "src"))

from deepgram_stt.accounts import key_from_db  # noqa: E402
from deepgram_stt.client import DeepgramClient  # noqa: E402
from deepgram_stt.srt import to_srt  # noqa: E402
from deepgram_stt.kagi_translate import (  # noqa: E402
    KagiQuotaError,
    _kagi,
    _send,
    blocks_of,
    translate_episode,
)

DB = ROOT / "dashboard" / "data" / "dashboard.db"


def collect_names(en_texts: list[str], limit: int = 14) -> list[str]:
    counts: dict[str, int] = {}
    for text in en_texts:
        for line in re.findall(r"^[A-Z].*$", text, flags=re.M):
            for w in re.findall(r"\b[A-Z][a-z]{2,}\b", line):
                if w[0].isupper() and w.lower() not in {"the", "you", "your", "and", "but", "what",
                                                        "where", "when", "who", "why", "how", "yes",
                                                        "not", "she", "he", "they", "his", "her",
                                                        "this", "that", "still", "even", "more", "was", "without", "then", "out",
                                                        "off", "from", "just", "yeah", "well", "here", "there", "one", "all"}:
                    counts[w] = counts.get(w, 0) + 1
    return [w for w, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= 2][:limit]


import re  # noqa: E402


def series_glossary_file(folder: Path, en_texts: list[str]) -> str:
    gf = folder / "glossary.txt"
    if gf.exists():
        return gf.read_text(encoding="utf-8")
    names = collect_names(en_texts)
    if not names:
        return ""
    kagi = _kagi()
    prompt = (
        "Given these recurring character names from a drama series, produce a Persian "
        "transliteration glossary in the exact form 'English → Persian', one per line, "
        "using natural Persian transliterations. Output ONLY the mapping lines.\n\n"
        + "\n".join(f"- {n}" for n in names)
    )
    raw = _send(kagi, prompt)
    lines = [ln.strip() for ln in raw.splitlines() if re.search(r"\s+(→|->)\s+", ln)]
    glossary = "\n".join(lines) if lines else raw.strip()
    gf.write_text(glossary, encoding="utf-8")
    print(f"glossary saved ({len(names)} names) -> {gf.name}")
    return glossary


def main() -> int:
    folder = Path(sys.argv[1]).resolve()
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 0
    skip_stt = "--skip-stt" in sys.argv
    mp4s = sorted(folder.glob("ep*.mp4"))[: limit or None]
    if not mp4s:
        print("no epNN.mp4 files found in", folder)
        return 1
    print(f"folder: {folder} | {len(mp4s)} episodes")

    # ---- step 1: English STT (Deepgram nova-3) ----
    if not skip_stt:
        key = key_from_db(str(DB))
        if not key:
            print("FATAL: no Deepgram key in the dashboard DB")
            return 1
        dg = DeepgramClient(api_key=key, proxy="auto")
        for mp4 in mp4s:
            en_srt = mp4.with_suffix(".en.srt")
            if en_srt.exists() and en_srt.stat().st_size > 0:
                continue
            print(f"[STT] {mp4.name} …", flush=True)
            t0 = time.time()
            t = dg.transcribe(mp4, lang="en")
            en_srt.write_text(to_srt(t), encoding="utf-8")
            print(f"[STT] {mp4.name}: {len(t.utterances)} cues, {t.duration:.0f}s, "
                  f"conf {sum(u.confidence for u in t.utterances) / max(1, len(t.utterances)):.3f} "
                  f"in {time.time() - t0:.0f}s", flush=True)

    en_texts = [p.read_text(encoding="utf-8") for p in sorted(folder.glob("ep*.en.srt"))]
    if not en_texts:
        print("FATAL: no en.srt files produced")
        return 1

    # ---- step 2: per-series glossary (once, cached in the folder) ----
    glossary = series_glossary_file(folder, en_texts)
    print(f"glossary: {glossary.count(chr(8594))} mappings" if glossary else "glossary: (none)")

    # ---- step 3: Kagi quality translation (multi-session rotation) ----
    from kagi_assistant import KagiAssistant

    import json as _json
    cfg = _json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    session_names = [n for n in ("acc7", "acc9", "acc6", "acc8", "acc3", "acc4", "acc5", "acc2", "acc1")
                     if n in (cfg.get("kagi", {}).get("sessions") or {})]
    clients = []
    for n in session_names:
        try:
            clients.append((n, KagiAssistant.from_config(session=n, config_file=str(ROOT / "config.json"))))
        except Exception as exc:  # noqa: BLE001 — a dead cookie must not stop the rest
            print(f"[FA] session {n}: unusable ({str(exc)[:80]})", flush=True)
    if not clients:
        print("FATAL: no usable Kagi session in config.json")
        return 1
    sname = lambda c: next(n for n, cl in clients if cl is c)

    # liveness ping: find the first session that actually responds (1 credit)
    while clients:
        n, cl = clients[0]
        try:
            _send(cl, "Reply with exactly one word: OK")
            print(f"[FA] session {n}: live", flush=True)
            break
        except Exception as exc:
            if "402" in str(exc) or "billing" in str(exc).lower():
                print(f"[FA] session {n}: quota exhausted — dropping", flush=True)
            else:
                print(f"[FA] session {n}: failed ({str(exc)[:100]}) — dropping", flush=True)
            clients.pop(0)
    else:
        print("FATAL: no live Kagi session — provide a fresh kagi_session cookie")
        return 1

    ok_n = fail_n = 0
    for en_path in sorted(folder.glob("ep*.en.srt")):
        fa_path = en_path.with_name(en_path.name.replace(".en.srt", ".fa.srt"))
        if fa_path.exists() and fa_path.stat().st_size > 0:
            continue
        en_srt = en_path.read_text(encoding="utf-8")
        print(f"[FA] {en_path.name} ({en_srt.count(' --> ')} cues) …", flush=True)
        translated = False
        while clients:
            _, kagi = clients[0]
            try:
                fa = translate_episode(kagi, en_srt, glossary)
                fa_path.write_text(fa, encoding="utf-8")
                ok_n += 1
                translated = True
                print(f"[FA] {fa_path.name}: done ({fa.count(' --> ')} cues) via {sname(kagi)}", flush=True)
                break
            except KagiQuotaError:
                dead_n, _ = clients.pop(0)
                print(f"[FA] session {dead_n}: quota exhausted — switching to next ({len(clients)} left)", flush=True)
                continue  # same episode, next session
            except Exception as exc:  # noqa: BLE001 — one bad episode must not stop the batch
                fail_n += 1
                translated = True  # counted as failed, but do not spin forever
                print(f"[FA] {en_path.name}: FAILED ({str(exc)[:160]})", flush=True)
                break
        if not translated and not clients:
            print(f"[FA] all sessions exhausted at {en_path.name} — progress is kept, re-run later")
            print(f"done: {ok_n} ok, {fail_n} failed (this run)")
            return 2
        time.sleep(2)
    print(f"batch complete: {ok_n} translated, {fail_n} failed")
    return 0 if fail_n == 0 else 2


if __name__ == "__main__":
    sys.exit(main())
