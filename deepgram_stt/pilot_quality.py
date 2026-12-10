"""Quality pilot: translate the same en SRT three ways and build a side-by-side.

  A = the current pipeline output (already on disk — Think-Fast single pass)
  B = Think-Fast TWO-PASS (translate → self-polish) + name glossary
  C = Kagi deepseek-v4-1-flash (the 15-model comparison winner)

Usage: python pilot_quality.py <en.srt> <current-fa.srt> <name>
Writes pilot-subs/<name>.B.fa.srt / .C.fa.srt + appends pilot-subs/comparison.md
"""
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "deepgram_stt" / "src"))
sys.path.insert(0, str(ROOT))  # translate_srt.py at the repo root

from deepgram_stt.accounts import key_from_db  # noqa: E402
from deepgram_stt.client import DeepgramClient  # noqa: E402
from kagi_assistant import KagiAssistant  # noqa: E402

TRANSLATE_SYSTEM = (
    "Translate the following English SRT subtitles into natural, colloquial Persian (Farsi). "
    "This is drama dialogue, so use natural spoken Persian, not formal written style.\n"
    "Rules:\n"
    "- Keep the EXACT same SRT structure: the same number of subtitles, the same indices, "
    "and the SAME timestamps unchanged. Do not merge, split, reorder or drop any block.\n"
    "- Translate only the text lines.\n"
    "- Your output MUST be ONLY the final Persian SRT file content. No explanations, "
    "no notes, no English text, no repeated copies."
)
POLISH_SYSTEM = (
    "You are a Persian subtitle editor improving a machine translation. The user gives you a "
    "Persian SRT file. Rewrite ONLY the text lines so they sound like natural spoken Persian "
    "drama dialogue — fix awkward wording, translate anything still in English, keep the tone "
    "conversational. HARD RULES: keep the EXACT same number of blocks, the same indices, the "
    "same timestamps; never merge or split lines. Output ONLY the corrected Persian SRT."
)

TS = re.compile(r"\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{1,2}:\d{2}:\d{2}[,.]\d{3}")
PERSIAN = re.compile(r"[\u0600-\u06FF]")


def extract_last_srt(text: str) -> str:
    matches = list(re.finditer(r"(?<!\d)1\s*\r?\n(?=\d{1,2}:\d{2}:\d{2}[,.]\d{3}\s*-->)", text))
    if not matches:
        raise ValueError("no SRT block found in model output")
    return text[matches[-1].start():].strip() + "\n"


def parse_blocks(srt: str):
    lines = srt.replace("\r\n", "\n").split("\n")
    blocks, cur = [], None
    for line in lines:
        if TS.search(line):
            if cur:
                blocks.append(cur)
            cur = {"ts": line, "text": []}
        elif cur is not None:
            if line.strip() == "" and cur["text"]:
                blocks.append(cur)
                cur = None
            elif line.strip():
                cur["text"].append(line.strip())
    if cur and cur["text"]:
        blocks.append(cur)
    return blocks


def rebuild_from_source(src_srt: str, fa_srt: str) -> str:
    src, fa = parse_blocks(src_srt), parse_blocks(fa_srt)
    if len(src) != len(fa):
        raise ValueError(f"block count mismatch: src={len(src)} fa={len(fa)}")
    out = []
    for i, (s, f) in enumerate(zip(src, fa), 1):
        out.append(f"{i}\n{s['ts']}\n" + "\n".join(f["text"]) + "\n")
    return "\n".join(out).strip() + "\n"


def validate_pair(src_srt: str, fa_srt: str) -> tuple[bool, str]:
    src, fa = parse_blocks(src_srt), parse_blocks(fa_srt)
    if len(src) != len(fa):
        return False, f"subtitle count mismatch: src={len(src)} fa={len(fa)}"
    for i, (s, f) in enumerate(zip(src, fa), 1):
        if s["ts"].replace(" ", "") != f["ts"].replace(" ", ""):
            return False, f"timestamp changed at sub {i}"
        text = " ".join(f["text"])
        letters = [c for c in text if c.isalpha()]
        if letters and sum(1 for c in letters if PERSIAN.match(c)) / len(letters) < 0.5:
            return False, f"sub {i} not Persian: {text[:60]!r}"
    return True, f"{len(fa)} subs ok"


def auto_glossary(src_srt: str) -> str:
    """Capitalized words appearing 2+ times mid-text = recurring names."""
    text = "\n".join(re.findall(r"^[A-Z].*$", src_srt, flags=re.M))
    counts: dict[str, int] = {}
    for w in re.findall(r"\b[A-Z][a-z]{2,}\b", text):
        if w not in {"The", "You", "Your", "And", "But", "What", "Where", "When", "Who", "Why", "How", "Yes", "Not", "She", "He", "They", "His", "Her", "This", "That", "Still", "Even", "More", "Without", "Was", "Then", "Wall"}:
            counts[w] = counts.get(w, 0) + 1
    names = [w for w, n in sorted(counts.items(), key=lambda kv: -kv[1]) if n >= 2][:8]
    if not names:
        return ""
    lines = "\n".join(f"- {n} → transliterate consistently (same Persian form everywhere)" for n in names)
    return f"Recurring character names to transliterate consistently:\n{lines}\n"


def two_pass_think(dg: DeepgramClient, src_srt: str, glossary: str) -> str:
    gl = f"\n\n{glossary}" if glossary else ""
    p1_raw = dg.think(TRANSLATE_SYSTEM + gl, src_srt)
    p1 = rebuild_from_source(src_srt, extract_last_srt(p1_raw))
    ok1, why1 = validate_pair(src_srt, p1)
    print(f"    pass1: {'VALID' if ok1 else 'INVALID (' + why1 + ')'}")
    if not ok1:
        raise ValueError(why1)
    p2_raw = dg.think(POLISH_SYSTEM, p1)
    p2 = rebuild_from_source(src_srt, extract_last_srt(p2_raw))
    ok2, why2 = validate_pair(src_srt, p2)
    print(f"    pass2: {'VALID' if ok2 else 'INVALID (' + why2 + ') — keeping pass1'}")
    return p2 if ok2 else p1


def kagi_translate(kagi: KagiAssistant, src_srt: str, glossary: str) -> str:
    prompt = (
        "Translate the following English SRT subtitles into natural, colloquial Persian (Farsi). "
        "This is drama dialogue, so use natural spoken Persian, not formal written style.\n"
        "Rules:\n"
        "- Keep the EXACT same SRT structure: the same number of subtitles, the same indices, "
        "and the SAME timestamps unchanged. Do not merge, split, reorder or drop any block.\n"
        "- Translate only the text lines.\n"
        f"- {glossary}\n"
        "- Your output MUST be ONLY the final Persian SRT file content. No explanations, "
        "no notes, no English text, no repeated copies.\n\n" + src_srt
    )
    _, content = kagi.send_message(prompt, enable_search=False)
    return rebuild_from_source(src_srt, extract_last_srt(content))


def main() -> int:
    en_path = Path(sys.argv[1])
    current_path = Path(sys.argv[2])
    name = sys.argv[3]
    out_dir = ROOT / "pilot-subs"
    out_dir.mkdir(exist_ok=True)
    src_srt = en_path.read_text(encoding="utf-8").strip()

    glossary = auto_glossary(src_srt)
    print(f"[{name}] glossary:", glossary.replace("\n", " | ")[:160] or "(none)")

    results: dict[str, tuple[bool, str, str]] = {}

    # A = current pipeline output
    results["A-current"] = (True, "existing pipeline output", current_path.read_text(encoding="utf-8"))

    # B = two-pass Think-Fast
    key = key_from_db(ROOT / "dashboard" / "data" / "dashboard.db")
    dg = DeepgramClient(api_key=key, proxy="auto")
    try:
        b = two_pass_think(dg, src_srt, glossary)
        ok, why = validate_pair(src_srt, b)
        results["B-twopass"] = (ok, why, b)
    except Exception as exc:
        results["B-twopass"] = (False, f"FAILED: {exc}", "")
    (out_dir / f"{name}.B.fa.srt").write_text(results["B-twopass"][2], encoding="utf-8")

    # C = Kagi deepseek (the comparison winner), throttled
    kagi = KagiAssistant.from_config()
    try:
        c = kagi_translate(kagi, src_srt, glossary)
        ok, why = validate_pair(src_srt, c)
        results["C-kagi"] = (ok, why, c)
    except Exception as exc:
        results["C-kagi"] = (False, f"FAILED: {exc}", "")
    (out_dir / f"{name}.C.fa.srt").write_text(results["C-kagi"][2], encoding="utf-8")

    # side-by-side comparison table (6 evenly spaced cues)
    src_blocks = parse_blocks(src_srt)
    n = len(src_blocks)
    picks = sorted({min(n - 1, round(i * (n - 1) / 5)) for i in range(6)})
    def fa_text(srt: str, idx: int) -> str:
        blocks = parse_blocks(srt)
        return " ".join(blocks[idx]["text"]) if idx < len(blocks) else "⚠ missing"
    md = [f"## {name} — {n} cues\n", "| # | EN | A current | B two-pass | C kagi |", "|---|---|---|---|---|"]
    for idx in picks:
        en = " ".join(src_blocks[idx]["text"])
        row = {k: fa_text(v[2], idx) if v[0] else "⚠ " + v[1] for k, v in results.items()}
        md.append(f"| {idx + 1} | {en} | {row['A-current']} | {row['B-twopass']} | {row['C-kagi']} |")
    md.append("")
    for k, (ok, why, _) in results.items():
        md.append(f"- **{k}**: {'✅ ' + why if ok else '❌ ' + why}")

    comp = out_dir / "comparison.md"
    with comp.open("a", encoding="utf-8") as f:
        f.write("\n".join(md) + "\n\n")
    print(f"[{name}] comparison written -> {comp}")
    time.sleep(5)  # Kagi throttle
    return 0


if __name__ == "__main__":
    sys.exit(main())
