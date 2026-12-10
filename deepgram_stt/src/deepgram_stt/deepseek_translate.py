"""DeepSeek fa-subtitle translation — the DEFAULT quality path (tools/ds_api).

The user's own DeepSeek web client (D:\\Project3\\ds-api, copied to
tools/ds_api) out-tested both Kagi and Think-Fast 2026-11-06 and the user
ACCEPTED it as the production path (ep2 A/B, zero flaws). Mirrors
tools/ds_translate.py:

- chunks of <= CHUNK_SIZE blocks; model timestamps NEVER trusted (text pairs
  with the SOURCE index+timestamps by block order)
- per-chunk block-count validation, one retry
- QC second pass (BBC+Netflix checklist + Persian orthography) — on QC failure
  the pre-QC text is kept: QC is an upgrade, never a dependency
- a series glossary (dramas.glossary) is prepended when present

Failure policy is the caller's (worker.py): ANY exception here fails the job —
there is NO silent fallback to Kagi/Think-Fast. A module-level circuit breaker
(cooldown) makes the worker fail the series' remaining jobs fast with a clear
error until the operator picks a path («ادامه با روش دوم»).
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
import time
from pathlib import Path

from .deepseek_tokens import is_auth_error, is_dead, load_tokens, make_client, mark_dead

CHUNK_SIZE = 40
TS_LINE = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}")
_EASTERN_DIGITS = "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
_DIGIT_MAP = str.maketrans(_EASTERN_DIGITS, "01234567890123456789")
REPO = Path(__file__).resolve().parents[4]
COOLDOWN_S = 900  # service-down (auth/network): fail fast for 15 minutes
COOLDOWN_VALIDATION_S = 120  # unparsable model output under load = brief pause
THROTTLE_S = 3.0  # sleep after every chunk — stay under the web rate limiter

_lock = threading.Lock()  # one web session at a time — serialized like Kagi
_down_until = 0.0  # circuit breaker: epoch until which deepseek is considered down
_down_reason = ""

PROMPT_HEAD = """You translate English subtitle blocks to natural, colloquial Persian (Farsi) for a drama series.
Rules (BBC + Netflix professional subtitle standards):
- Keep the EXACT same number of SRT blocks in the same order; output ONLY the translated SRT (index + timestamp lines unchanged, text translated). No explanations.
- Translate the FULL dialogue naturally as one continuous conversation, not block-by-block; every sentence must read like spoken Iranian Persian. COLLOQUIAL register always: خونه not خانه، هسته/هست نه است، می‌کنه نه می‌کند — dialogue never sounds written/formal.
- FIDELITY FIRST: never change the meaning. Idioms, disowning vs divorce, questions vs commands, "kill YOU" vs "kill ME" — the who/what/when of every sentence must match the English exactly. Never "improve" the plot.
- Keep names (people, places, companies) as consistent Persian transliterations — never translate a company name literally.
- Keep dollar amounts as دلار — NEVER convert to toman; never invent currencies. Money units transliterate literally: "penny" = «پنی» ("every penny" = «هر پنی»), "cent" = «سنت» — never قِران or تومان.
- Modern-life words in natural Iranian usage: "stream/live stream" = «پخش زنده» (never استریم); "is a waste" (of a broadcast) = «وقت تلف کردنه» not «هدر می‌ره».
- Never change the verb TENSE and never change WHO the verb's object is (the doctor tells the patient «ممکنه تو رو بکشه», not «منو»).
- Fix cue-boundary splits: a sentence continuing in the next block must still read correctly.
- Spell-check every line: no typos and no foreign words leaking in (e.g. «حواست» NOT «حواسنت», no English/Russian words inside the Persian text).
- The output must be 100% Persian script — any English word (already, zero, ...) or foreign word inside a line is a BUG; translate it instead.
- Avoid garbled verb forms like «بکشتت» — if unsure, use a simpler correct form.
PERSIAN-SPECIFIC rules (استاندارد زیرنویس فارسی):
- نیم‌فاصله (ZWNJ) everywhere it belongs: می‌رفت، نمی‌خواد، خانه‌ها، زیباترین، به‌عنوان — never a full space inside these.
- Persian punctuation ONLY: comma = «،», question mark = «؟», quotes = «» — never doubled ?! or !!!, never «;» (نقطه‌ویرگول ممنوع).
- Numbers as PERSIAN digits: ۴۴۰، ۲۰ هزار — never 440.
- A continuing sentence must not split between: ضمیر و فعل، صفت و موصوف، مضاف و مضاف‌الیه، اسم و نام خانوادگی، اجزای فعل مرکبی، اصطلاح و ضرب‌المثل.
- Ellipsis «…» for pauses over 2 seconds and interrupted sentences; dash «-» at the start of each speaker's line when two speakers share one block.
"""
PROMPT_TAIL = "\n\nHere is part {i} of {n} of the SRT. Translate ONLY these blocks, same format:\n\n"

QC_PROMPT_HEAD = """You are a Persian subtitle QUALITY-CHECK editor following BBC + Netflix professional standards.
Below are the ENGLISH source blocks and their CURRENT Persian translation. Fix ONLY the Persian lines that violate these rules; leave every good line UNCHANGED:
1. MEANING FIDELITY: any line whose meaning differs from the English (wrong who/what, tense change, question vs command, idiom lost) — re-translate it correctly.
2. NAMES: people/places/companies must be consistent transliterations, never literally translated.
3. MONEY: dollar amounts stay دلار — never تومان/تومن, never invented currencies.
4. SPELLING: fix typos («حواست» not «حواسنت») and remove any non-Persian word (English/Russian/Korean) inside a line.
5. GRAMMAR: every construction must parse as natural spoken Iranian Persian; no garbled verbs («بکشتت»), no word salad, no broken ezafe chains.
6. FEMALE/MALE agreement: «معشوقه» for a mistress (woman), etc.
7. PERSIAN ORTHOGRAPHY: نیم‌فاصله correct (می‌رفت، خانه‌ها), Persian punctuation («،» «؟» «»»), Persian digits (۴۴۰ not 440), no «;», no doubled ?/!, ellipsis «…» for pauses/interruptions.
Do NOT restyle good lines, do NOT drop or merge blocks, do NOT add commentary.
Output ONLY the full corrected Persian SRT — same block count, same order, same timestamps.
"""


class DeepSeekUnavailable(Exception):
    """Token/session/service problem — the operator should switch paths."""


class DeepSeekAuthFailure(DeepSeekUnavailable):
    """Auth-flavored failure on ONE token — the caller should rotate to the
    next configured token (still a DeepSeekUnavailable for the worker's
    fail-stop policy, so cooldown behavior is unchanged)."""


def token_present() -> bool:
    return bool(load_tokens())


def deepseek_down() -> tuple[bool, str]:
    """(True, reason) while the circuit breaker is open."""
    return time.time() < _down_until, _down_reason


def _mark_down(reason: str) -> None:
    global _down_until, _down_reason
    # validation failures under load = brief pause; auth/network = long pause
    cooldown = COOLDOWN_VALIDATION_S if "chunk validation" in reason else COOLDOWN_S
    with _lock:
        _down_until = time.time() + cooldown
        _down_reason = reason[:200]


def _client(token: str):
    import sys  # noqa: PLC0415

    return make_client(token)


def blocks_of(srt: str) -> list[dict]:
    """[{idx, ts, text:[lines]}] — split on timestamp lines; numeric index lines
    (which precede each timestamp) are captured for re-rendering."""
    blocks: list[dict] = []
    cur: dict | None = None
    pending_idx = ""
    for line in srt.replace("\r\n", "\n").split("\n"):
        if TS_LINE.search(line):
            if cur:
                blocks.append(cur)
            cur = {"idx": pending_idx, "ts": line, "text": []}
            pending_idx = ""
        elif cur is None:
            pending_idx = line.strip()
        elif line.strip().isdigit():
            pending_idx = line.strip()  # index of the NEXT block (cur still open)
        else:
            cur["text"].append(line)
    if cur:
        blocks.append(cur)
    for b in blocks:
        while b["text"] and not b["text"][-1].strip():
            b["text"].pop()
    return blocks


def render_chunk_source(blocks: list[dict]) -> str:
    lines = []
    for i, b in enumerate(blocks, 1):
        lines.append(str(i))
        lines.append(b["ts"].strip())
        lines.extend(b["text"])
        lines.append("")
    return "\n".join(lines)


def render_chunk_pair(en_blocks: list[dict], fa_texts: list[str]) -> str:
    lines = []
    for b, t in zip(en_blocks, fa_texts):
        lines.append(str(b["idx"] or ""))
        lines.append(b["ts"].strip())
        lines.append("EN: " + " ".join(b["text"]))
        lines.append("FA: " + t)
        lines.append("")
    return "\n".join(lines)


def extract_chunk_text(response: str, expected: int) -> list[str] | None:
    """Pull text lines back out by timestamp lines; validate block count.

    Two model-output hazards (bug-hunt 2026-11-11 MED):
    - chatter after the last cue ("Note: ...") used to merge into the final
      published subtitle — a blank line closes a cue's text region;
    - the echoed NEXT block's index is dropped BY VALUE (it must equal the
      next block's number) or when directly followed by a timestamp — the old
      blanket isdigit() filter also killed legitimate pure-number TEXT cues
      like «۴۴۰»."""
    lines = response.replace("\r\n", "\n").split("\n")
    # a digits-only line directly before a timestamp (no blank between) is an
    # index/echo; the scan deliberately stops at blank lines — a number TEXT
    # cue before a blank is text, not an index
    followed_by_ts = [False] * len(lines)
    for i, line in enumerate(lines):
        s = line.strip()
        if s and s.isdigit():
            for j in range(i + 1, len(lines)):
                if not lines[j].strip():
                    break
                followed_by_ts[i] = bool(TS_LINE.search(lines[j].strip()))
                break
    out_blocks: list[list[str]] = []
    cur: list[str] | None = None
    closed = False
    for i, line in enumerate(lines):
        if TS_LINE.search(line):
            if cur:
                out_blocks.append(cur)
            cur, closed = [], False
        elif cur is None:
            continue  # chatter before the first timestamp
        else:
            s = line.strip()
            if not s:
                if cur:
                    closed = True  # blank inside/after a cue → text region over
            elif not closed and not (s.isdigit() and (followed_by_ts[i] or s.translate(_DIGIT_MAP) == str(len(out_blocks) + 2))):
                cur.append(s)
    if cur:
        out_blocks.append(cur)
    if len(out_blocks) != expected:
        return None
    return [" ".join(b).strip() for b in out_blocks]


def glossary_for(con: sqlite3.Connection, drama_id: str) -> str:
    try:
        row = con.execute("SELECT glossary FROM dramas WHERE drama_id = ?", (drama_id,)).fetchone()
        if row and row["glossary"]:
            items = json.loads(row["glossary"])
            if isinstance(items, list):
                return "; ".join(items)
    except Exception:  # noqa: BLE001 — glossary is an upgrade, never a dependency
        pass
    return ""


def _send_chunk(client, chat_name: str, prompt: str, expected: int, label: str) -> list[str]:
    import asyncio  # noqa: PLC0415 — chat() is async, run it synchronously here

    for attempt in (1, 2):
        async def _collect():
            return [p async for p in client.chat(chat_name, prompt)]

        text = "".join(asyncio.run(_collect())).strip()
        got = extract_chunk_text(text, expected)
        if got is not None:
            time.sleep(THROTTLE_S)  # breathe between chats — avoid the rate limiter
            return got
        print(f"[deepseek] {label}: block-count mismatch (attempt {attempt}), retrying", flush=True)
        time.sleep(3)
    raise DeepSeekUnavailable(f"{label}: chunk validation failed twice")


def _run_episode(
    client, blocks: list[dict], chunks: list[list[dict]], glossary: str, chat_name: str, label: str
) -> str:
    """Translate one episode with a fixed client; raises DeepSeekAuthFailure on
    an auth-flavored failure so the caller can rotate to the next token."""
    n = len(chunks)
    texts: list[str] = []
    for i, chunk in enumerate(chunks, 1):
        head = PROMPT_HEAD
        if glossary:
            head += f"- Character names, transliterate consistently: {glossary}\n"
        prompt = head + PROMPT_TAIL.format(i=i, n=n) + render_chunk_source(chunk)
        try:
            texts.extend(_send_chunk(client, chat_name, prompt, len(chunk), f"{label} chunk {i}/{n}"))
        except DeepSeekUnavailable:
            raise
        except Exception as exc:  # noqa: BLE001 — network/auth/anything → unavailable
            if is_auth_error(exc):
                raise DeepSeekAuthFailure(f"{label}: {exc!r}"[:300]) from exc
            raise DeepSeekUnavailable(f"{label}: {exc!r}"[:300]) from exc

    # ---- QC pass; ANY QC failure keeps the pre-QC text (upgrade, never a gate)
    if len(texts) != len(blocks):
        raise DeepSeekUnavailable(f"{label}: total blocks {len(texts)} != {len(blocks)}")
    result: list[str] = []
    off = 0
    for i, chunk in enumerate(chunks, 1):
        current = texts[off : off + len(chunk)]
        off += len(chunk)
        head = QC_PROMPT_HEAD
        if glossary:
            head += f"- Known name transliterations: {glossary}\n"
        prompt = head + f"\nPart {i} of {n}:\n\n" + render_chunk_pair(chunk, current)
        try:
            result.extend(_send_chunk(client, f"{chat_name}-qc", prompt, len(chunk), f"{label} qc {i}/{n}"))
        except Exception as exc:  # noqa: BLE001 — QC never blocks the translation
            print(f"[deepseek] {label} qc {i}/{n} failed ({str(exc)[:100]}) — keeping pre-QC text", flush=True)
            result.extend(current)

    out = []
    for b, t in zip(blocks, result):
        out.append(b["idx"])
        out.append(b["ts"].strip())
        out.append(t)
        out.append("")
    return "\n".join(out) + "\n"


def deepseek_episode(con: sqlite3.Connection, drama_id: str, ep_number: int, en_srt: str) -> str:
    """One episode EN SRT -> Persian SRT text (source timestamps verbatim).
    Raises DeepSeekUnavailable on any service/validation problem.

    Multi-account rotation: the token list is built once per attempt; when a
    chat fails with an auth-flavored error the token is marked dead IN MEMORY
    and the next token retries the episode in the same job. DeepSeekUnavailable
    is raised only when every token is dead/exhausted (cooldown policy
    unchanged for the worker)."""
    blocks = blocks_of(en_srt)
    if not blocks:
        raise DeepSeekUnavailable("english SRT has no blocks")
    chunks = [blocks[i : i + CHUNK_SIZE] for i in range(0, len(blocks), CHUNK_SIZE)]
    glossary = glossary_for(con, drama_id)
    label = f"{drama_id} ep{ep_number:02d}"

    tokens = load_tokens()
    if not tokens:
        raise DeepSeekUnavailable(f"no deepseek tokens configured under {REPO / 'tools' / 'ds_api' / '.deepseek'}")

    with _lock:  # one web session at a time — the whole episode is serialized
        last: Exception | None = None
        tried = 0
        for tok_label, tok in tokens:
            if is_dead(tok_label):
                continue  # already failed auth earlier in this process
            tried += 1
            try:
                client = _client(tok)
            except Exception as exc:  # noqa: BLE001 — client build never succeeds with a dead token
                mark_dead(tok_label)
                print(f"[deepseek] token {tok_label} unusable ({str(exc)[:120]}) — rotating", flush=True)
                last = exc
                continue
            # a FRESH conversation per translation attempt: the named-chat store
            # persists across worker restarts, and a failed attempt's poisoned
            # history (rate-limit refusals, partial output) would re-break every
            # retry — ep29 failed identically 3× until this became unique
            chat_name = f"fa-{drama_id}-ep{ep_number:02d}-{uuid.uuid4().hex[:6]}"
            try:
                return _run_episode(client, blocks, chunks, glossary, chat_name, label)
            except DeepSeekAuthFailure as exc:
                mark_dead(tok_label)
                print(f"[deepseek] token {tok_label} dead ({str(exc)[:120]}) — rotating to next token", flush=True)
                last = exc
                continue
        if tried == 0:
            raise DeepSeekUnavailable(f"{label}: all {len(tokens)} configured token(s) already dead in this process")
        raise DeepSeekUnavailable(
            f"{label}: all {len(tokens)} configured token(s) exhausted — last error: {str(last)[:200]}"
        )


def deepseek_clip(en_srt: str, label: str = "Instagram clip") -> str:
    """Translate a standalone clip without reading or inventing series data."""
    blocks = blocks_of(en_srt)
    if not blocks:
        raise DeepSeekUnavailable(f"{label}: english SRT has no blocks")
    chunks = [blocks[i : i + CHUNK_SIZE] for i in range(0, len(blocks), CHUNK_SIZE)]
    tokens = load_tokens()
    if not tokens:
        raise DeepSeekUnavailable(f"no deepseek tokens configured under {REPO / 'tools' / 'ds_api' / '.deepseek'}")

    with _lock:
        last: Exception | None = None
        tried = 0
        for tok_label, tok in tokens:
            if is_dead(tok_label):
                continue
            tried += 1
            try:
                client = _client(tok)
            except Exception as exc:
                mark_dead(tok_label)
                print(f"[deepseek] token {tok_label} unusable ({str(exc)[:120]}) — rotating", flush=True)
                last = exc
                continue
            chat_name = f"fa-clip-{uuid.uuid4().hex[:8]}"
            try:
                return _run_episode(client, blocks, chunks, "", chat_name, label)
            except DeepSeekAuthFailure as exc:
                mark_dead(tok_label)
                print(f"[deepseek] token {tok_label} dead ({str(exc)[:120]}) — rotating to next token", flush=True)
                last = exc
        if tried == 0:
            raise DeepSeekUnavailable(f"{label}: all {len(tokens)} configured token(s) already dead in this process")
        raise DeepSeekUnavailable(
            f"{label}: all {len(tokens)} configured token(s) exhausted — last error: {str(last)[:200]}"
        )
