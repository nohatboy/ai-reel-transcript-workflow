"""Self-contained WebVTT → SRT conversion (no cross-package dependency)."""
from __future__ import annotations

import re

_TAG_PATTERN = re.compile(r"<[^>]+>")
_HTML_ENTITIES = {"&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'"}
_TIMESTAMP = re.compile(r"(?:(\d+):)?(\d+):(\d+)(?:[.,](\d{1,3}))?")


def _parse_seconds(text: str) -> float | None:
    m = _TIMESTAMP.search(text)
    if not m:
        return None
    hours = int(m.group(1) or 0)
    minutes = int(m.group(2) or 0)
    seconds = int(m.group(3) or 0)
    millis = int((m.group(4) or "0").ljust(3, "0"))
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


def _srt_timestamp(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    hours, rem = divmod(milliseconds, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _clean_text(line: str) -> str:
    text = _TAG_PATTERN.sub("", line)
    for entity, char in _HTML_ENTITIES.items():
        text = text.replace(entity, char)
    return text.strip()


def vtt_to_srt(vtt: str) -> str:
    """Convert WebVTT markup to SRT, deduplicating consecutive identical cues."""
    cues: list[tuple[float, float, str]] = []
    start: float | None = None
    end: float | None = None
    text_lines: list[str] = []

    def flush() -> None:
        nonlocal start, end, text_lines
        if start is not None and end is not None:
            text = "\n".join(text_lines).strip()
            if text and (not cues or cues[-1][2] != text):
                cues.append((start, end, text))
        start = end = None
        text_lines = []

    for raw_line in vtt.splitlines():
        line = raw_line.rstrip("\r")
        if not line.strip():
            flush()
            continue
        if line.startswith(("WEBVTT", "NOTE", "STYLE", "REGION", "Kind:", "Language:")):
            continue
        if "-->" in line:
            flush()
            left, _, right = line.partition("-->")
            start = _parse_seconds(left)
            end = _parse_seconds(right)
            continue
        if start is not None:
            text_lines.append(_clean_text(line))
    flush()

    blocks = []
    for index, (cue_start, cue_end, text) in enumerate(cues, start=1):
        blocks.append(f"{index}\n{_srt_timestamp(cue_start)} --> {_srt_timestamp(cue_end)}\n{text}\n")
    return "\n".join(blocks)
