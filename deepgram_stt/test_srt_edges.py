"""Regression tests for the SRT text-edge fixes (bug-hunt 2026-11-11 MED).

Covers: pure-number TEXT cues (۴۴۰) surviving parse_blocks / extract_chunk_text /
normalize_index_digits, model chatter after the last cue being dropped, and the
validate() tripwire only rejecting un-normalized Eastern-digit INDEX lines.

Run from tools/deepgram_stt:
    python -I test_srt_edges.py        (plain, exit 1 on failure)
    python -I -m pytest test_srt_edges.py -q   (if pytest is available)
"""

import sys

from src.deepgram_stt.srt import normalize_index_digits, parse_blocks, validate
from src.deepgram_stt.deepseek_translate import extract_chunk_text


def test_number_text_cue_survives_parse_blocks():
    srt = "7\n00:01:00,000 --> 00:01:05,000\n۴۴۰\n\n8\n00:01:05,000 --> 00:01:09,000\nمتن\n"
    blocks = parse_blocks(srt)
    assert [b.text for b in blocks] == ["۴۴۰", "متن"], [b.text for b in blocks]


def test_number_text_cue_at_eof():
    srt = "1\n00:00:00,000 --> 00:00:02,000\nمتن\n\n2\n00:00:02,000 --> 00:00:04,000\n۴۴۰"
    blocks = parse_blocks(srt)
    assert blocks[-1].text == "۴۴۰", [b.text for b in blocks]


def test_chatter_after_last_cue_dropped():
    srt = (
        "95\n00:44:00,000 --> 00:44:04,000\nمتن آخر\n\n"
        "Note: this translation preserves tone.\nHere is the SRT.\n"
    )
    blocks = parse_blocks(srt)
    assert len(blocks) == 1 and blocks[0].text == "متن آخر", [(b.text,) for b in blocks]


def test_validate_tripwire_persian_number_text_ok():
    ok, reason = validate("1\n00:00:00,000 --> 00:00:02,000\n۴۴۰\n", "fa")
    assert ok, reason


def test_validate_tripwire_persian_index_still_fails():
    ok, reason = validate("۱\n00:00:00,000 --> 00:00:02,000\nمتن\n", "fa")
    assert not ok and "index line" in reason, (ok, reason)


def test_normalize_keeps_persian_number_text():
    srt = "۱\n۰۰:۰۰:۰۰,۰۰۰ --> ۰۰:۰۰:۰۲,۰۰۰\n۴۴۰\n\n۲\n۰۰:۰۰:۰۲,۰۰۰ --> ۰۰:۰۰:۰۴,۰۰۰\nمتن\n"
    fixed = normalize_index_digits(srt)
    assert "۴۴۰" in fixed, fixed  # TEXT keeps its Persian digits
    assert "00:00:00,000 --> 00:00:02,000" in fixed, fixed  # structure normalized
    ok, reason = validate(fixed, "fa")
    assert ok, reason


def test_extract_chunk_number_text_kept():
    resp = "1\n00:00:00,000 --> 00:00:02,000\nمتن\n۴۴۰\n\n2\n00:00:02,000 --> 00:00:04,000\nدوم\n"
    texts = extract_chunk_text(resp, 2)
    assert texts == ["متن ۴۴۰", "دوم"], texts


def test_extract_chunk_echo_index_dropped():
    resp = "1\n00:00:00,000 --> 00:00:02,000\nمتن\n۲\n\n2\n00:00:02,000 --> 00:00:04,000\nدوم\n"
    texts = extract_chunk_text(resp, 2)
    assert texts == ["متن", "دوم"], texts


def test_extract_chunk_chatter_dropped():
    resp = "1\n00:00:00,000 --> 00:00:02,000\nمتن\n\nNote: this is a translation.\n"
    texts = extract_chunk_text(resp, 1)
    assert texts == ["متن"], texts


def test_wellformed_unchanged():
    srt = "1\n00:00:00,000 --> 00:00:02,000\nخط اول\nخط دوم\n\n2\n00:00:02,000 --> 00:00:04,000\nمتن\n"
    blocks = parse_blocks(srt)
    assert [b.text for b in blocks] == ["خط اول خط دوم", "متن"]


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    failed = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {fn.__name__}: {exc}")
    print(f"{len(fns) - failed}/{len(fns)} passed")
    sys.exit(1 if failed else 0)
