"""Kagi-based Persian translation — the default subtitle translation path.

Chunked translation with a per-series glossary and source-timestamp rebuilding:
- chunks of ≤ CHUNK_SIZE blocks (small messages extract reliably from model output)
- the series glossary (dramas.glossary, built ONCE per series and cached in the
  DB) is prepended to every chunk so character names stay consistent across episodes
- model-emitted timestamps are NEVER trusted: translated text pairs with source
  timestamps by block order (the 2026-10-26 Kagi-task lesson)
- every result passes normalize_index_digits + the caller's validate() gate

Failures raise — the worker falls back to the Think-Fast path on ANY exception,
so Kagi stays an upgrade, never a hard dependency.
"""
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

CHUNK_SIZE = 40  # blocks per Kagi message
THROTTLE = 6.0  # seconds between messages — Kagi 403-blocks after ~20 rapid calls
REPO_ROOT = Path(__file__).resolve().parents[4]

_lock = threading.Lock()  # KagiAssistant calls are serialized pool-wide

REBUILD_NAMES = (
    "Given these recurring character names from a drama series, produce a Persian "
    "transliteration glossary in the exact form 'English → Persian', one per line, "
    "using natural Persian transliterations (no English letters left in). "
    "Output ONLY the mapping lines."
)


class KagiQuotaError(Exception):
    """billing/quota exhausted — callers should stop using Kagi for now."""

# circuit breaker: a 402 billing_limit_reached means Kagi is dead for the WHOLE
# billing period — retrying per episode (and sleeping 60s in the glossary
# retry) burned ~60s of every worker thread per episode
# (observed 2026-11-11: ~85% of translation wall time was doomed Kagi retries).
_quota_dead_until = 0.0
_QUOTA_BREAKER_S = 30 * 60


def _is_quota_dead_error(exc: Exception) -> bool:
    msg = str(exc)
    return "402" in msg or "billing" in msg.lower()


def _note_quota_dead() -> None:
    global _quota_dead_until
    _quota_dead_until = time.time() + _QUOTA_BREAKER_S


def _quota_open() -> bool:
    return time.time() < _quota_dead_until


def _kagi() -> "object":
    from kagi_assistant import KagiAssistant

    return KagiAssistant.from_config(config_file=str(REPO_ROOT / "config.json"))


def _config_enabled() -> bool:
    """config.json kagi.subtitles defaults to ON; false disables the path."""
    try:
        cfg = json.loads((REPO_ROOT / "config.json").read_text(encoding="utf-8"))
        return cfg.get("kagi", {}).get("subtitles", True) is not False
    except Exception:
        return True


def _send(kagi, prompt: str) -> str:
    """One throttled, serialized Kagi message. Raises KagiQuotaError on 402."""
    with _lock:
        _, content = kagi.send_message(prompt, enable_search=False)
    time.sleep(THROTTLE)
    return content


def _extract_last_srt(text: str) -> str:
    matches = list(re.finditer(r"(?<!\d)1\s*\r?\n(?=\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->)", text))
    if not matches:
        raise ValueError("no SRT block found in model output")
    return text[matches[-1].start():].strip() + "\n"


TS_LINE = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}")
_EASTERN_DIGITS = "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
_DIGIT_MAP = str.maketrans(_EASTERN_DIGITS, "01234567890123456789")


def blocks_of(srt: str) -> list[dict]:
    """[(timestamp-line, [text lines])] — split on timestamp lines; works for
    BOTH source and model output (the numeric index is ignored)."""
    blocks, cur = [], None
    for line in srt.replace("\r\n", "\n").split("\n"):
        if TS_LINE.search(line):
            if cur:
                blocks.append(cur)
            cur = {"ts": line, "text": []}
        elif cur is not None:
            if line.strip() == "" and cur["text"]:
                blocks.append(cur)
                cur = None
            elif line.strip():
                s = line.strip()
                # an echoed NEXT block's index (by VALUE) is structure, not text
                # — the blanket-isdigit approach would also kill «۴۴۰» text
                # (bug-hunt 2026-11-11 MED)
                if not (s.isdigit() and s.translate(_DIGIT_MAP) == str(len(blocks) + 2)):
                    cur["text"].append(s)
    if cur and cur["text"]:
        blocks.append(cur)
    return blocks


def _chunks(src_srt: str, size: int = CHUNK_SIZE) -> list[str]:
    """Split an SRT into ≤size-block chunks, each renumbered 1..n as standalone SRT."""
    blocks = blocks_of(src_srt)
    out = []
    for start in range(0, len(blocks), size):
        part = blocks[start:start + size]
        pieces = []
        for i, b in enumerate(part, 1):
            pieces.append(f"{i}\n{b['ts']}\n" + "\n".join(b["text"]))
        out.append("\n\n".join(pieces) + "\n")
    return out


def _pair_by_order(chunk_src: str, chunk_fa: str) -> str:
    src, fa = blocks_of(chunk_src), blocks_of(chunk_fa)
    if len(src) != len(fa):
        raise ValueError(f"block count mismatch: src={len(src)} fa={len(fa)}")
    out = []
    for i, (s, f) in enumerate(zip(src, fa), 1):
        out.append(f"{i}\n{s['ts']}\n" + "\n".join(f["text"]))
    return "\n\n".join(out) + "\n"


def translate_episode(kagi, en_srt: str, glossary: str = "") -> str:
    """Translate one episode's en SRT → Persian SRT (source timestamps, normalized)."""
    from deepgram_stt.srt import normalize_index_digits

    source_blocks = blocks_of(en_srt)
    chunks = _chunks(en_srt)
    gloss = f"\n\nCHARACTER/BRAND NAME GLOSSARY — use these exact Persian forms:\n{glossary}\n" if glossary else ""
    merged = []
    for i, chunk_src in enumerate(chunks):
        prompt = (
            TRANSLATE_RULES
            + gloss
            + "\n\nThe SRT to translate:\n\n"
            + chunk_src
        )
        fa_chunk = None
        last_err = ""
        for attempt in range(1, 4):
            try:
                raw = _send(kagi, prompt)
                fa_chunk = _pair_by_order(chunk_src, _extract_last_srt(raw))
                break
            except ValueError as exc:
                last_err = str(exc)  # structure drift — a fresh attempt usually fixes it
                time.sleep(3)
            except Exception as exc:
                msg = str(exc)
                if _is_quota_dead_error(exc):
                    _note_quota_dead()
                    raise KagiQuotaError(f"Kagi quota exhausted: {msg}") from exc
                if "403" in msg or "permission" in msg.lower():
                    time.sleep(60)  # the documented rate-block — recovers after a minute
                last_err = msg
                if attempt == 3:
                    raise
                time.sleep(3)
        if fa_chunk is None:
            raise ValueError(f"chunk {i + 1}/{len(chunks)} failed after retries: {last_err}")
        merged.append(fa_chunk)
    # merge chunk outputs (each chunk's timestamps already match its own source
    # slice, and the slices cover the source in order) — belt+braces: re-pair
    # with the SOURCE blocks by order before writing
    blocks = [b for chunk in merged for b in blocks_of(chunk)]
    if len(blocks) != len(source_blocks):
        raise ValueError(f"merged count mismatch: {len(blocks)} != {len(source_blocks)}")
    out = []
    for i, (s, f) in enumerate(zip(source_blocks, blocks), 1):
        out.append(f"{i}\n{s['ts']}\n" + "\n".join(f["text"]))
    return normalize_index_digits("\n\n".join(out).strip() + "\n")


TRANSLATE_RULES = (
    "Translate the following English SRT subtitles into natural, colloquial Persian (Farsi). "
    "This is drama dialogue, so use natural spoken Persian, not formal written style.\n"
    "Rules:\n"
    "- Keep the EXACT same SRT structure: the same number of subtitles, the same indices, "
    "and the SAME timestamps unchanged. Do not merge, split, reorder or drop any block.\n"
    "- Translate only the text lines.\n"
    "- Your output MUST be ONLY the final Persian SRT file content. No explanations, "
    "no notes, no English text, no repeated copies."
)


def collect_names(en_texts: list[str], limit: int = 14) -> list[str]:
    """Recurring capitalized words across the series' dialogue = character names."""
    counts: dict[str, int] = {}
    stop = {"The", "You", "Your", "And", "But", "What", "Where", "When", "Who", "Why", "How",
            "Yes", "Not", "She", "He", "They", "His", "Her", "This", "That", "Still", "Even",
            "More", "Without", "Was", "Then", "It's", "I'm", "Don't", "We're", "If", "So",
            "No", "Now", "Here", "There", "Get", "Go", "Let", "One", "All", "Are", "Did",
            "Can", "Come", "Out", "Off", "Okay", "OK", "Hey", "Oh", "Mr", "Mrs", "Miss"}
    for text in en_texts:
        for line in re.findall(r"^[A-Z].*$", text, flags=re.M):
            for w in re.findall(r"\b[A-Z][a-z]{2,}\b", line):
                if w not in stop:
                    counts[w] = counts.get(w, 0) + 1
    return [w for w, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= 2][:limit]


def series_glossary(con: sqlite3.Connection, drama_id: str, en_texts: list[str]) -> str:
    """Build (once per series, cached in dramas.glossary) and return the glossary.

    Retries the mapping call once after 60s — Kagi's rate-block (403) recovers
    after a minute. Returns '' when no names are found (translation still runs,
    just without name consistency)."""
    row = con.execute("SELECT glossary FROM dramas WHERE drama_id = ?", (drama_id,)).fetchone()
    if row and row[0]:
        return str(row[0])
    names = collect_names(en_texts)
    if not names:
        return ""
    kagi = _kagi()
    mapping = None
    for attempt in (1, 2):
        try:
            mapping = _send(kagi, REBUILD_NAMES + "\n\n" + "\n".join(f"- {n}" for n in names))
            break
        except Exception as exc:  # noqa: BLE001 — the 403 rate-block recovers after ~60s
            if _is_quota_dead_error(exc):
                _note_quota_dead()
                raise  # billing period exhausted — the retry (and its 60s sleep) is pointless
            if attempt == 2:
                raise
            print(f"[kagi] glossary build blocked ({str(exc)[:80]}) — retrying in 60s", flush=True)
            time.sleep(60)
    # models wrap the mapping in chatter — keep only 'X → Y' (or 'X -> Y') lines
    lines = [ln.strip() for ln in mapping.splitlines() if re.search(r"\s+(→|->)\s+", ln)]
    glossary = "\n".join(lines) if lines else mapping.strip()
    con.execute("UPDATE dramas SET glossary = ?, updated_at = ? WHERE drama_id = ?",
                (glossary, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), drama_id))
    con.commit()
    return glossary


def kagi_episode(con: sqlite3.Connection, drama_id: str, ep_number: int, en_srt: str,
                 outdir: str | None) -> str:
    """Full fa-quality path for one episode: glossary (cached) + chunked translate.

    Raises on any problem — the worker falls back to Think-Fast. Gated by
    config.json kagi.subtitles (default on)."""
    if not _config_enabled():
        raise RuntimeError("kagi.subtitles disabled in config.json")
    if _quota_open():
        raise KagiQuotaError("Kagi quota circuit-breaker open after a recent 402 — skipping straight to the fallback")
    kagi = _kagi()
    # series glossary: gather the en texts of this drama (first ~40 episodes' files
    # on disk give the name census; en_srt itself is always included). A glossary
    # failure must NOT skip the Kagi translation — it only loses name consistency.
    texts = [en_srt]
    if outdir:
        for p in sorted(Path(outdir).glob("ep*.en.srt"))[:40]:
            try:
                texts.append(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    try:
        glossary = series_glossary(con, drama_id, texts)
    except Exception as exc:  # noqa: BLE001 — degrade gracefully, still translate
        print(f"[kagi] glossary build failed ({str(exc)[:100]}) — translating without it", flush=True)
        glossary = ""
    return translate_episode(kagi, en_srt, glossary)
