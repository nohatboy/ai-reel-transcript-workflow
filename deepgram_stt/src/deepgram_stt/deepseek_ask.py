"""Generic one-shot DeepSeek task (system+user -> text) over the ds_api web client.

The bridge EVERY non-subtitle AI feature uses (drama_meta fa_name/captions/
hashtags, the dashboard's captions card via spawn): the request arrives as JSON
on stdin ``{"system": "...", "user": "..."}`` and the reply leaves as JSON on
stdout ``{"ok": true, "text": "..."}`` — UTF-8 end to end, no console encoding
pitfalls (the Windows shim/charmap lesson).

The system+user are folded into ONE message (the web chat has no system role —
same trick the Kagi path uses). Any failure exits non-zero with
``{"ok": false, "error": "..."}`` so the caller can fall back to method 2.

Direct use (drama_meta): ``from .deepseek_ask import ask_once``.
CLI use (Node spawn):    ``python -I -m deepgram_stt.deepseek_ask < task.json``
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from .deepseek_tokens import is_auth_error, is_dead, load_tokens, make_client, mark_dead

REPO = Path(__file__).resolve().parents[4]
DS_API = REPO / "tools" / "ds_api"

# the vendored client is NOT pip-installed — put it on the path at import time
# so `import deepseek_tool` works everywhere in this module (even under -I)
if str(DS_API) not in sys.path:
    sys.path.insert(0, str(DS_API))


class DeepSeekAskError(Exception):
    """Token/session/network/empty-reply — the caller should fall back."""


def ask_once(system: str, user: str) -> str:
    """One throwaway-session round-trip; raises DeepSeekAskError on ANY failure.

    Multi-account rotation: on an auth-flavored failure the token is marked
    dead IN MEMORY and the next configured token retries in the same call;
    DeepSeekAskError is raised only when no token is left (or the failure is
    not auth-related)."""
    import deepseek_tool  # noqa: PLC0415 — needs the runtime sys.path insert first

    tokens = load_tokens()
    if not tokens:
        raise DeepSeekAskError(f"no deepseek tokens configured under {DS_API / '.deepseek'}")

    async def _run(tok: str) -> str:
        client = make_client(tok)
        session_id = await client.create_chat_session()
        parts = [p async for p in client.complete(session_id, f"{system}\n\n{user}")]
        return "".join(parts).strip()

    last: Exception | None = None
    tried = 0
    for label, tok in tokens:
        if is_dead(label):
            continue  # already failed auth earlier in this process
        tried += 1
        try:
            text = asyncio.run(_run(tok))
        except deepseek_tool.DeepSeekError as exc:
            if is_auth_error(exc):
                mark_dead(label)
                print(f"[deepseek-ask] token {label} dead ({str(exc)[:120]}) — rotating", flush=True)
                last = exc
                continue
            raise DeepSeekAskError(f"deepseek: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 — network/anything → caller falls back
            if is_auth_error(exc):
                mark_dead(label)
                print(f"[deepseek-ask] token {label} dead ({str(exc)[:120]}) — rotating", flush=True)
                last = exc
                continue
            raise DeepSeekAskError(f"deepseek: {exc!r}"[:300]) from exc
        if not text:
            raise DeepSeekAskError("deepseek: empty reply")
        return text
    if tried == 0:
        raise DeepSeekAskError(f"deepseek: all {len(tokens)} configured token(s) already dead in this process")
    raise DeepSeekAskError(f"deepseek: all {len(tokens)} token(s) exhausted — last: {str(last)[:200]}")


def _main() -> int:
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8")
        except (AttributeError, OSError):
            pass
    try:
        task = json.loads(sys.stdin.read())
        text = ask_once(str(task["system"]), str(task["user"]))
        print(json.dumps({"ok": True, "text": text}, ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001 — the JSON error IS the contract
        print(json.dumps({"ok": False, "error": str(exc)[:300]}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(_main())
