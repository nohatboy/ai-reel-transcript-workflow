"""SRT/VTT builders + validation helpers.

Building cues from Deepgram utterances, and the validation contract every
generated subtitle must pass before the queue accepts it:
  - parseable timestamps, chronological order
  - the target script actually present (Persian for fa, Latin for en)
  - for translations: identical block count to the source
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Transcript

TS = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})")
PERSIAN = re.compile(r"[؆-ۿ]")


def fmt_time(seconds: float, sep: str = ",") -> str:
    ms = int(round((seconds - int(seconds)) * 1000))
    # carry a rounding overflow (0.9995 -> 1000ms)
    total = int(seconds)
    if ms >= 1000:
        ms -= 1000
        total += 1
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def to_srt(transcript: Transcript) -> str:
    out: list[str] = []
    for i, u in enumerate(transcript.utterances, 1):
        out += [str(i), f"{fmt_time(u.start)} --> {fmt_time(u.end)}", u.transcript.strip(), ""]
    return "\n".join(out).rstrip() + "\n"


def to_vtt(transcript: Transcript) -> str:
    out = ["WEBVTT", ""]
    for u in transcript.utterances:
        out += [f"{fmt_time(u.start, '.')} --> {fmt_time(u.end, '.')}", u.transcript.strip(), ""]
    return "\n".join(out).rstrip() + "\n"


@dataclass
class Block:
    index: int
    start_s: float
    end_s: float
    text: str


def parse_blocks(srt: str) -> list[Block]:
    """Parse an SRT into timed blocks; raises ValueError on malformed input.

    Two model-output hazards (bug-hunt 2026-11-11 MED):
    - a blank line ends a cue's text — anything after it inside the same cue is
      model chatter ("Note: ...") and must not ship in the published subtitle;
    - a digits-only line is an index ONLY when it directly precedes a
      timestamp (or equals the next block's number) — the old blanket
      isdigit() filter silently dropped legitimate pure-number TEXT cues like
      «۴۴۰»."""
    blocks: list[Block] = []
    current_ts: tuple[float, float] | None = None
    text: list[str] = []
    idx = 0
    pending_digit: str | None = None  # digits-only line awaiting its lookahead
    cue_closed = False                # blank seen — this cue's text region is over
    for line in srt.replace("\r\n", "\n").split("\n"):
        m = TS.search(line)
        if m:
            pending_digit = None  # directly before a timestamp → was an index
            if current_ts is not None:
                idx += 1
                blocks.append(Block(idx, current_ts[0], current_ts[1], " ".join(text).strip()))
            g = [int(x) for x in m.groups()]
            current_ts = (
                g[0] * 3600 + g[1] * 60 + g[2] + g[3] / 1000,
                g[4] * 3600 + g[5] * 60 + g[6] + g[7] / 1000,
            )
            text = []
            cue_closed = False
        elif not line.strip():
            if current_ts is not None:
                if pending_digit is not None:
                    # a number line followed by a blank is cue TEXT unless it
                    # happens to be the echoed NEXT block's index
                    if _to_ascii_digits(pending_digit) != str(idx + 2):
                        text.append(pending_digit)
                    pending_digit = None
                if text:
                    cue_closed = True
        elif line.strip().isdigit():
            if pending_digit is not None and current_ts is not None and not cue_closed:
                if _to_ascii_digits(pending_digit) != str(idx + 2):
                    text.append(pending_digit)  # NOT followed by a ts → text
            pending_digit = line.strip()
        else:
            if pending_digit is not None:
                if current_ts is not None and not cue_closed and _to_ascii_digits(pending_digit) != str(idx + 2):
                    text.append(pending_digit)
                pending_digit = None
            if current_ts is not None and not cue_closed:
                text.append(line.strip())
    if pending_digit is not None and current_ts is not None and not cue_closed and _to_ascii_digits(pending_digit) != str(idx + 2):
        text.append(pending_digit)  # EOF: a number-text cue at the very end
    if current_ts is not None:
        idx += 1
        blocks.append(Block(idx, current_ts[0], current_ts[1], " ".join(text).strip()))
    if not blocks:
        raise ValueError("no timed blocks found")
    return blocks


def validate(srt: str, lang: str, expect_blocks: int | None = None) -> tuple[bool, str]:
    """True when the subtitle meets the contract; (ok, reason) either way."""
    try:
        blocks = parse_blocks(srt)
    except ValueError as exc:
        return False, f"unparseable: {exc}"
    # tripwire: a Persian/Arabic-digit line that DIRECTLY PRECEDES a timestamp
    # means the cue INDICES were never normalized (normalize_index_digits) —
    # the Remotion parser would silently drop cues. An Eastern-digit line
    # followed by anything else is legitimate Persian-number TEXT («۴۴۰») and
    # must NOT fail validation (bug-hunt 2026-11-11 MED).
    all_lines = srt.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(all_lines):
        s = line.strip()
        if s and set(s) <= set(_EASTERN_DIGITS):
            nxt = next((l.strip() for l in all_lines[i + 1:] if l.strip()), "")
            if _TS_LINE_RE.search(nxt):
                return False, "non-ASCII (Persian/Arabic) index line present — run normalize_index_digits()"
    # also catch Eastern digits in timestamp lines (HH:MM:SS,mmm --> HH:MM:SS,mmm)
    ts_line_re = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}")
    for line in srt.replace("\r\n", "\n").split("\n"):
        if ts_line_re.search(line):
            # check if this timestamp line contains any Eastern digits
            if any(c in _EASTERN_DIGITS for c in line):
                return False, "timestamp line contains Eastern digits — run normalize_index_digits()"
    if any(b.end_s < b.start_s for b in blocks):
        return False, "a block ends before it starts"
    if expect_blocks is not None and len(blocks) != expect_blocks:
        return False, f"block count {len(blocks)} != source {expect_blocks}"
    chars = "".join(b.text for b in blocks).replace(" ", "")
    if not chars:
        return False, "all blocks empty"
    if lang == "fa":
        persian = sum(1 for c in chars if PERSIAN.match(c))
        if persian / len(chars) < 0.5:
            return False, f"not Persian enough ({persian}/{len(chars)} letters)"
    else:  # en: Latin letters must dominate the output
        latin = sum(1 for c in chars if c.isascii() and c.isalpha())
        if latin / len(chars) < 0.5:
            return False, f"not Latin enough ({latin}/{len(chars)} letters)"
    return True, f"{len(blocks)} blocks ok"


def extract_last_srt(text: str) -> str:
    """Models sometimes prefix the SRT with chatter — take from the last '1\\n00:...' to the end."""
    matches = list(re.finditer(r"(?<!\d)1\s*\r?\n(?=\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->)", text))
    if matches:
        return text[matches[-1].start():].strip() + "\n"
    # already clean
    if TS.search(text):
        return text.strip() + "\n"
    raise ValueError("no SRT block found in model output")


# Persian (۰-۹) and Arabic-Indic (٠-٩) digits -> ASCII
_EASTERN_DIGITS = "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩"
_DIGIT_MAP = str.maketrans(_EASTERN_DIGITS, "01234567890123456789")
_TS_LINE_RE = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}")


def _to_ascii_digits(s: str) -> str:
    return s.translate(_DIGIT_MAP)


def _next_non_empty_before_blank(lines: list[str], start: int) -> str:
    """First non-empty line at/after `start`, WITHOUT crossing a blank line —
    a cue's index is adjacent to its timestamp in the template format, and a
    blank line belongs to the next cue's region (or to chatter)."""
    for line in lines[start:]:
        if not line.strip():
            return ""
        if line.strip():
            return line.strip()
    return ""


def normalize_index_digits(srt: str) -> str:
    """Models sometimes 'localize' the numeric parts of SRT structure — cue
    indices (۱، ۲، …) AND timestamps (۰۰:۰۰:۰۴,۵۰۰). The Remotion lenient SRT
    parser only recognizes ASCII digits there and silently drops every cue,
    so rewrite digit lines and timestamp lines to ASCII. Persian digits inside
    cue TEXT stay (they belong to the translation) — an Eastern-digit line is
    only rewritten when it directly precedes a timestamp, i.e. is actually an
    index (bug-hunt 2026-11-11 MED: the old rewrite corrupted «۴۴۰» text)."""
    out = []
    lines = srt.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            out.append(line)
        elif "-->" in stripped:
            out.append(stripped.translate(_DIGIT_MAP))
        elif set(stripped) <= set(_EASTERN_DIGITS):
            if _TS_LINE_RE.search(_next_non_empty_before_blank(lines, i + 1)):
                out.append(stripped.translate(_DIGIT_MAP))
            else:
                out.append(line)  # Persian-number TEXT — keep as-is
        else:
            out.append(line)
    return "\n".join(out)
