"""Auto-generate a series' Persian metadata (fa_name + long caption + short caption +
default hashtags) after the manager saves it from the TikTok discovery grid.

Spawned detached by saveDramaAction (app/dramas/actions.ts) so the save returns
instantly; results land in the dramas table when this process finishes.

Quality path (2026-11-06, user-approved): DeepSeek (tools/ds_api web client) →
method 2: Kagi deepseek (all sessions from config.json, rotating on quota/auth
failure) → fallback: Think-Fast (DeepgramClient.think). Never overwrites a field
the manager already filled — only empty/fa-missing fields are generated.

Usage: python -m deepgram_stt.drama_meta --db <dashboard.db> --drama <drama_id>
"""
import argparse
import json
import re
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]

OUTPUT_WRAPPER = (
    "Wrap the final Persian answer between the markers <<<ANS>>> and <<<END>>> — nothing "
    "before, between, or after them except the answer itself."
)

TITLE_SYSTEM = (
    "Translate this drama series TITLE into natural, catchy Persian (Farsi) — the way a "
    "Persian streaming channel would title it. Keep it short (one line, no quotes). "
    + OUTPUT_WRAPPER
)
DESC_SYSTEM = (
    "Translate this drama series description into natural, conversational Persian (Farsi), "
    "engaging and teaser-like, keeping paragraph breaks. No hashtags, no quotes. "
    + OUTPUT_WRAPPER
)
SHORT_SYSTEM = (
    "From this Persian series description write ONE short Persian caption for an Instagram "
    "post: at most 200 characters, 1-2 sentences, teasing the story without spoiling the "
    "ending. No hashtags, no quotes. " + OUTPUT_WRAPPER
)
HASHTAGS_SYSTEM = (
    "You write the DEFAULT Persian hashtag line for an Instagram page publishing Persian "
    "AI-generated drama reels. From the series name and description produce ONE line of "
    "4-6 short Persian hashtags, space-separated, starting with #سریال — genre/story "
    "relevant, tappable, no English, no commentary. " + OUTPUT_WRAPPER
)


def _kagi_sessions(config_file: Path) -> list[tuple[str, object]]:
    """All configured Kagi sessions, default-session first — for quota rotation."""
    from kagi_assistant import KagiAssistant

    cfg = json.loads(config_file.read_text(encoding="utf-8"))
    kagi = cfg.get("kagi", {}) or {}
    sessions = kagi.get("sessions") or {}
    default = kagi.get("default_session")
    names = ([default] if default and default in sessions else []) + \
            [n for n in sessions if n != default]
    out = []
    for n in names:
        try:
            out.append((n, KagiAssistant.from_config(session=n, config_file=str(config_file))))
        except Exception as exc:  # noqa: BLE001 — a dead cookie must not stop the rest
            print(f"[kagi] session {n}: unusable ({str(exc)[:80]})", flush=True)
    return out


def _think_fast(db_path: Path) -> "object | None":
    """Think-Fast fallback client (Deepgram nova's think endpoint), key from the DB."""
    try:
        sys.path.insert(0, str(ROOT / "tools" / "deepgram_stt" / "src"))
        from deepgram_stt.accounts import key_from_db
        from deepgram_stt.client import DeepgramClient

        key = key_from_db(str(db_path))
        if not key:
            return None
        return DeepgramClient(api_key=key, proxy="auto")
    except Exception as exc:  # noqa: BLE001
        print(f"[think-fast] client unavailable: {str(exc)[:100]}", flush=True)
        return None


def extract_answer(text: str, multiline: bool) -> str:
    """Pull the answer out of a model response: <<<ANS>>>…<<<END>>> markers first,
    then (for single-line answers) the last non-empty line — models put their
    final answer last and the chatter before it. Marker FRAGMENTS the model
    sometimes writes half-open («<<<وقتی») are stripped from the edges."""
    m = re.search(r"<<<ANS>>>\s*(.*?)\s*<<<END>>>", text, flags=re.S)
    if m:
        out = m.group(1).strip()
    else:
        # wrapper-only lines (<<<, ANS, END>>>, …) are noise — drop them BEFORE
        # picking the last line, else a half-open marker erases the answer
        junk = re.compile(r"^(?:<{2,}|>{2,}|ANS|END|<<<ANS|<<<END|ANS>>>|END>>>)[\s>]*$")
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not junk.match(ln.strip())]
        out = lines[-1].strip() if (lines and not multiline) else text.strip()
    # edge cleanup: stray output-wrapper fragments like <<<, <<<ANS, END>>>, >>>
    out = re.sub(r"^(?:<{2,}\s*(?:ANS\s*)?|(?:ANS\s*)?>{2,}\s*)+", "", out)
    out = re.sub(r"\s*(?:<{2,}\s*(?:END\s*)?|(?:END\s*)?>{2,}\s*)+$", "", out)
    out = re.sub(r"^(?:ANS|END)\b\s*", "", out)
    out = re.sub(r"\s*\b(?:ANS|END)$", "", out)
    return out.strip()


def _send_via(kagi, system: str, user: str) -> str:
    from deepgram_stt.client import THINK_ENDPOINT  # noqa: F401 — kept for parity

    # KagiAssistant.send_message is prompt-only (no system role) — fold the
    # system rules into the user message
    _, text = kagi.send_message(system + "\n\n" + user, enable_search=False)
    return text.strip()


def _send_think(client, system: str, user: str) -> str:
    return client.think(system, user)


def main() -> int:
    # Persian output through pipes/redirects — the Windows charmap lesson
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True, type=Path)
    ap.add_argument("--drama", required=True)
    args = ap.parse_args()

    con = sqlite3.connect(str(args.db))
    con.row_factory = sqlite3.Row
    row = con.execute("SELECT * FROM dramas WHERE drama_id = ?", (args.drama,)).fetchone()
    if row is None:
        print(f"drama {args.drama} not found")
        return 1
    name = (row["name"] or "").strip()
    desc = (row["description"] or "").strip()
    fa_name = (row["fa_name"] or "").strip()
    long_fa = (row["caption_long_fa"] or "").strip()
    short = (row["caption_short"] or "").strip()

    if not name and not desc:
        print("drama has neither name nor description — nothing to generate")
        return 1

    config_file = ROOT / "config.json"
    sessions = _kagi_sessions(config_file)
    think_client = None  # created lazily only when Kagi is exhausted

    def generate(system: str, user: str, multiline: bool = False) -> str:
        """DeepSeek (accepted default) → Kagi across all sessions → Think-Fast.
        Raises only when every backend is dead."""
        nonlocal think_client
        errors = []
        try:
            from .deepseek_ask import ask_once
            return extract_answer(ask_once(system, user), multiline)
        except Exception as exc:  # noqa: BLE001 — DeepSeek down → method 2
            errors.append(f"deepseek: {str(exc)[:100]}")
            print(f"[deepseek] unavailable ({str(exc)[:100]}) — Kagi/Think-Fast fallback", flush=True)
        for sname, kagi in sessions:
            try:
                return extract_answer(_send_via(kagi, system, user), multiline)
            except Exception as exc:  # noqa: BLE001 — rotate to the next session
                errors.append(f"{sname}: {str(exc)[:80]}")
        if think_client is None:
            think_client = _think_fast(args.db)
        if think_client is not None:
            try:
                return extract_answer(_send_think(think_client, system, user), multiline)
            except Exception as exc:  # noqa: BLE001
                errors.append(f"think-fast: {str(exc)[:80]}")
        raise RuntimeError(" | ".join(errors) or "no translation backend")

    def set_field(column: str, value: str) -> None:
        con.execute(f"UPDATE dramas SET {column} = ?, updated_at = ? WHERE drama_id = ?",
                    (value, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), args.drama))
        con.commit()

    try:
        if not fa_name and name:
            fa_name_new = generate(TITLE_SYSTEM, name, multiline=False)
            set_field("fa_name", fa_name_new)
            refetched = con.execute("SELECT fa_name FROM dramas WHERE drama_id = ?", (args.drama,)).fetchone()
            fa_name = (refetched["fa_name"] or "").strip()
            print(f"fa_name: {fa_name}", flush=True)
        if not long_fa and desc:
            long_new = generate(DESC_SYSTEM, desc, multiline=True)
            set_field("caption_long_fa", long_new)
            long_fa = long_new
            print(f"caption_long_fa: {len(long_new)} chars", flush=True)
        if not short and (long_fa or desc):
            source = long_fa or desc
            short_new = generate(SHORT_SYSTEM, source, multiline=False)
            set_field("caption_short", short_new)
            short = short_new
            print(f"caption_short: {short_new[:60]}…", flush=True)
        if not (row["hashtags"] or "").strip() and (name or desc):
            tags = generate(HASHTAGS_SYSTEM, f"{name}\n\n{desc}".strip(), multiline=False)
            set_field("hashtags", tags)
            print(f"hashtags: {tags[:80]}", flush=True)
        print("drama metadata generation complete", flush=True)
        return 0
    except Exception as exc:  # noqa: BLE001 — report, never crash silently
        print(f"drama metadata generation FAILED: {str(exc)[:300]}", flush=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
