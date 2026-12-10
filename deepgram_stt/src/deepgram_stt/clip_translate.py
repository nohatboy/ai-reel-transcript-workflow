"""Translate an Instagram clip SRT using the configured subtitle engine."""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

from deepgram_stt.accounts import key_from_db
from deepgram_stt.client import DeepgramClient
from deepgram_stt.deepseek_translate import deepseek_clip
from deepgram_stt.kagi_translate import _config_enabled, _kagi, translate_episode
from deepgram_stt.srt import extract_last_srt, normalize_index_digits, parse_blocks, validate


def _engine(db_path: Path) -> str:
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = con.execute("SELECT value FROM subtitle_settings WHERE key = 'default_engine'").fetchone()
        return str(row[0]) if row else "kagi"
    finally:
        con.close()


def translate(en_srt: str, db_path: Path, label: str) -> str:
    expected = len(parse_blocks(en_srt))
    if expected == 0:
        raise ValueError("English SRT has no subtitle blocks")

    engine = _engine(db_path)
    if engine not in {"kagi", "auto"}:
        raise ValueError(f"unsupported subtitle engine: {engine}")

    if engine == "kagi" and _config_enabled():
        try:
            result = translate_episode(_kagi(), en_srt)
        except Exception as exc:
            print(f"Kagi clip translation failed; using Deepgram fallback: {exc}", file=sys.stderr, flush=True)
        else:
            ok, reason = validate(result, "fa", expect_blocks=expected)
            if ok:
                return result
            print(f"Kagi clip translation failed validation ({reason}); using Deepgram fallback", file=sys.stderr, flush=True)

    if engine == "auto":
        result = deepseek_clip(en_srt, label)
    else:
        api_key = key_from_db(db_path)
        if not api_key:
            raise RuntimeError("no enabled Deepgram account is available for translation fallback")
        result = normalize_index_digits(extract_last_srt(DeepgramClient(api_key).translate_srt(en_srt)))

    ok, reason = validate(result, "fa", expect_blocks=expected)
    if not ok:
        raise ValueError(f"clip translation failed validation: {reason}")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--label", default="Instagram clip")
    args = parser.parse_args(argv)
    try:
        source = args.input.read_text(encoding="utf-8-sig")
        translated = translate(source, args.db, args.label)
        args.output.write_text(translated, encoding="utf-8")
        print(f"{args.label}: {len(parse_blocks(translated))} blocks -> {args.output}")
        return 0
    except Exception as exc:
        print(f"clip translation failed: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
