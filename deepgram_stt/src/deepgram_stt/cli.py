"""deepgram-stt CLI: transcribe a media file and/or translate an SRT to Persian."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .accounts import key_from_db
from .client import DeepgramClient, DeepgramError
from .srt import extract_last_srt, normalize_index_digits, parse_blocks, to_srt, to_vtt, validate

EPILOG = """examples:
  deepgram-stt transcribe ep38.mp4 --lang en --srt-out ep38.en.srt
  deepgram-stt translate ep38.en.srt --out ep38.fa.srt
  deepgram-stt subtitles ep38.mp4 --srt-out ep38.en.srt --fa-out ep38.fa.srt"""


def _key(args) -> str:
    key = getattr(args, "key", None) or (key_from_db(args.db) if getattr(args, "db", None) else None)
    if not key:
        raise SystemExit("no api key: pass --key or --db pointing at the dashboard database")
    return key


def cmd_transcribe(args) -> int:
    client = DeepgramClient(_key(args))
    t = client.transcribe(args.file, lang=args.lang)
    srt = to_srt(t)
    ok, why = validate(srt, args.lang)
    if not ok:
        raise SystemExit(f"transcript failed validation: {why}")
    (Path(args.srt_out) if args.srt_out else Path(args.file).with_suffix(f".{args.lang}.srt")).write_text(srt, encoding="utf-8")
    if args.vtt_out:
        Path(args.vtt_out).write_text(to_vtt(t), encoding="utf-8")
    if args.json:
        print(json.dumps({"duration": t.duration, "cues": len(t.utterances),
                          "confidence": round(sum(u.confidence for u in t.utterances) / max(1, len(t.utterances)), 4)}))
    else:
        print(f"{args.file}: {t.duration:.1f}s, {len(t.utterances)} cues -> {args.srt_out or '(stdout)'}")
    return 0


def cmd_translate(args) -> int:
    client = DeepgramClient(_key(args))
    src = Path(args.srt).read_text(encoding="utf-8")
    expect = len(parse_blocks(src))
    raw = client.translate_srt(src)
    fa = normalize_index_digits(extract_last_srt(raw))
    ok, why = validate(fa, "fa", expect_blocks=expect)
    if not ok:
        raise SystemExit(f"translation failed validation: {why}")
    out = Path(args.out) if args.out else Path(args.srt).with_suffix(".fa.srt")
    out.write_text(fa, encoding="utf-8")
    print(f"{args.srt}: {expect} blocks -> {out}")
    return 0


def cmd_subtitles(args) -> int:
    """Convenience: en SRT (via STT) + Persian SRT (via Think-Fast) in one command."""
    client = DeepgramClient(_key(args))
    media, srt_out, fa_out = Path(args.file), Path(args.srt_out), Path(args.fa_out)
    if srt_out.exists():
        print(f"en srt exists, skipping STT: {srt_out}")
        en_srt = srt_out.read_text(encoding="utf-8")
    else:
        t = client.transcribe(media, lang="en")
        en_srt = to_srt(t)
        ok, why = validate(en_srt, "en")
        if not ok:
            raise SystemExit(f"transcript failed validation: {why}")
        srt_out.write_text(en_srt, encoding="utf-8")
        if args.vtt_out:
            Path(args.vtt_out).write_text(to_vtt(t), encoding="utf-8")
        print(f"en: {t.duration:.1f}s, {len(t.utterances)} cues -> {srt_out}")
    fa = normalize_index_digits(extract_last_srt(client.translate_srt(en_srt)))
    ok, why = validate(fa, "fa", expect_blocks=len(parse_blocks(en_srt)))
    if not ok:
        raise SystemExit(f"translation failed validation: {why}")
    fa_out.write_text(fa, encoding="utf-8")
    print(f"fa: {len(parse_blocks(fa))} blocks -> {fa_out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="deepgram-stt", description=__doc__.splitlines()[0], epilog=EPILOG,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--key", help="api key (default: read from the dashboard db)")
        sp.add_argument("--db", help="dashboard sqlite file to read an enabled account from")

    p = sub.add_parser("transcribe", help="media file -> SRT via nova-3")
    p.add_argument("file"); p.add_argument("--lang", default="en", choices=["en", "fa", "multi"])
    p.add_argument("--srt-out"); p.add_argument("--vtt-out"); p.add_argument("--json", action="store_true")
    common(p); p.set_defaults(fn=cmd_transcribe)

    p = sub.add_parser("translate", help="English SRT -> Persian SRT via Think-Fast")
    p.add_argument("srt"); p.add_argument("--out")
    common(p); p.set_defaults(fn=cmd_translate)

    p = sub.add_parser("subtitles", help="media file -> en SRT + fa SRT")
    p.add_argument("file"); p.add_argument("--srt-out", required=True)
    p.add_argument("--fa-out", required=True); p.add_argument("--vtt-out")
    common(p); p.set_defaults(fn=cmd_subtitles)

    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.fn(args)
    except (DeepgramError, SystemExit) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return getattr(exc, "code", 1) if isinstance(exc, SystemExit) else 1


if __name__ == "__main__":
    sys.exit(main())
