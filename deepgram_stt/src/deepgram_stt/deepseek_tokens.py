"""Multi-account DeepSeek token store + rotation helpers (shared).

WHY a token DIRECTORY: the single-session web token expires roughly daily and
one dead token used to fail the whole production path. Multiple accounts
(``.deepseek/tokens/token-1.txt``, ``token-2.txt``, ...) let the translator
rotate to the next live account instead of failing the episode; the legacy
single ``.deepseek/token`` file keeps working as a fallback so nothing breaks
before the operator adds more tokens.

Dead-token marks are IN-MEMORY ONLY (label -> epoch): files are never deleted
so the operator can refresh a token's contents and the next process start
picks it up again. Tokens themselves are never logged or returned anywhere
except to the client constructor.
"""
from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
DS_API = REPO / "tools" / "ds_api"
TOKENS_DIR = DS_API / ".deepseek" / "tokens"
LEGACY_TOKEN_FILE = DS_API / ".deepseek" / "token"

_dead: dict[str, float] = {}  # label -> epoch when marked dead (this process only)
_dead_lock = threading.Lock()


def ensure_tokens_dir() -> Path:
    """Create tokens/ + its .gitignore. WHY the .gitignore: every file inside
    is a live credential — an accidental `git add .` must never commit them."""
    TOKENS_DIR.mkdir(parents=True, exist_ok=True)
    gi = TOKENS_DIR / ".gitignore"
    if not gi.exists():
        gi.write_text("*\n!.gitignore\n", encoding="utf-8")
    return TOKENS_DIR


def load_tokens() -> list[tuple[str, str]]:
    """All configured tokens as (label, token): ``tokens/token-N.txt`` files in
    name order first, falling back to the legacy single ``token`` file."""
    ensure_tokens_dir()
    out: list[tuple[str, str]] = []
    for f in sorted(TOKENS_DIR.glob("token-*.txt")):
        tok = f.read_text(encoding="utf-8").strip()
        if tok:
            out.append((f.stem, tok))
    if not out and LEGACY_TOKEN_FILE.exists():
        tok = LEGACY_TOKEN_FILE.read_text(encoding="utf-8").strip()
        if tok:
            out.append(("token", tok))
    return out


def token_present() -> bool:
    return bool(load_tokens())


def mark_dead(label: str) -> None:
    """Mark one token dead for the rest of this process (timestamp kept for
    logs; the file itself is never touched)."""
    with _dead_lock:
        _dead[label] = time.time()


def is_dead(label: str) -> bool:
    return label in _dead


def dead_since(label: str) -> float | None:
    return _dead.get(label)


def is_auth_error(exc: BaseException) -> bool:
    """Liberal auth-flavored failure detection — a false 'auth' only costs us a
    rotation attempt; a missed one fails the whole episode, so err on matching:
    the vendored DeepSeekAuthError, INVALID_TOKEN, 401, or 'token'/'auth' in
    the message."""
    try:
        import deepseek_tool  # noqa: PLC0415 — path is set by make_client()

        if isinstance(exc, deepseek_tool.DeepSeekAuthError):
            return True
    except ImportError:
        pass
    low = (str(exc) + repr(exc)).lower()
    return any(
        k in low
        for k in ("invalid_token", "invalid token", "unauthorized", "401", "auth", "token", "login")
    )


def make_client(token: str):
    """Build a DeepSeekClient for one token (vendored client is not pip-installed)."""
    if str(DS_API) not in sys.path:
        sys.path.insert(0, str(DS_API))
    from deepseek_tool import DeepSeekClient  # noqa: PLC0415 — heavy import kept lazy

    client = DeepSeekClient(user_token=token)
    if not client.config.user_token:
        raise ValueError("no token on client")
    return client
