"""HTTP client for Deepgram: STT (/v1/listen) and Think-Fast LLM (/v1/think)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import requests

from .models import Transcript, Utterance

STT_ENDPOINT = "https://api.deepgram.com/v1/listen"
THINK_ENDPOINT = "https://agent.deepgram.com/v1/think"
LOCAL_PROXY = "http://127.0.0.1:8118"
USER_AGENT = "Mozilla/5.0"

# Persian-forced translation prompt — the same contract the Kagi path used:
# output ONLY a valid SRT with an identical block count.
TRANSLATE_SYSTEM = (
    "You translate English subtitle blocks to natural, colloquial Persian (Farsi). "
    "Keep the exact SRT format: index line, timestamp line, then the translated text. "
    "Keep the number of blocks identical to the input. Do not merge or split blocks. "
    "Use informal conversational Persian when the English is informal. "
    "Write proper nouns the way Iranians write them (ننسی، وینسنت). "
    "Output ONLY the translated SRT — no explanations, no notes."
)


class DeepgramError(RuntimeError):
    """API-level failure (auth, quota, transport, or bad payload)."""


def resolve_proxy(proxy: str | None = "auto") -> dict[str, str] | None:
    """The local privoxy is required for Deepgram from this network; 'auto' probes it."""
    if proxy == "auto":
        try:
            requests.head("https://api.deepgram.com", proxies={"http": LOCAL_PROXY, "https": LOCAL_PROXY}, timeout=3)
            return {"http": LOCAL_PROXY, "https": LOCAL_PROXY}
        except requests.RequestException:
            return None
    if proxy:
        return {"http": proxy, "https": proxy}
    return None


class DeepgramClient:
    """One API key, both endpoints. Thread-safe (a fresh Session per call)."""

    def __init__(self, api_key: str, proxy: str | None = "auto", timeout: float = 240.0):
        self.api_key = api_key
        self.proxies = resolve_proxy(proxy)
        self.timeout = timeout

    # -- STT --------------------------------------------------------------

    def transcribe(self, media_path: str | Path, lang: str = "en") -> Transcript:
        """Pre-recorded transcription. Accepts mp4 directly (no audio extraction)."""
        path = Path(media_path)
        content_type = self._sniff_content_type(path)
        params = {"model": "nova-3", "language": lang, "smart_format": "true", "utterances": "true"}
        last_exc: Exception | None = None
        for attempt in range(1, 4):
            try:
                with path.open("rb") as fh:
                    r = requests.post(
                        STT_ENDPOINT,
                        params=params,
                        headers={"Authorization": f"Token {self.api_key}", "Content-Type": content_type},
                        data=fh,
                        proxies=self.proxies,
                        timeout=self.timeout,
                    )
                if r.status_code == 200:
                    return self._parse_stt(r.json())
                if r.status_code in (401, 403):
                    raise DeepgramError(f"auth failed ({r.status_code}): {self._msg(r)}")
                if r.status_code == 429:
                    raise DeepgramError(f"rate limited (429): {self._msg(r)}")
                raise DeepgramError(f"STT HTTP {r.status_code}: {self._msg(r)}")
            except DeepgramError:
                raise
            except requests.RequestException as exc:
                last_exc = exc
                time.sleep(2 * attempt)
        raise DeepgramError(f"STT transport failure after retries: {last_exc}")

    @staticmethod
    def _parse_stt(data: dict[str, Any]) -> Transcript:
        try:
            channel = data["results"]["channels"][0]["alternatives"][0]
            uts = data["results"].get("utterances") or []
            utterances = [
                Utterance(start=float(u["start"]), end=float(u["end"]), transcript=u["transcript"], confidence=float(u.get("confidence", 1.0)))
                for u in uts
            ]
            if not utterances:
                # fall back to the whole-channel transcript as one cue
                utterances = [Utterance(start=0.0, end=float(data["metadata"]["duration"]), transcript=channel["transcript"])]
            return Transcript(duration=float(data["metadata"]["duration"]), utterances=utterances)
        except (KeyError, TypeError, ValueError) as exc:
            raise DeepgramError(f"unexpected STT response shape: {exc}") from exc

    @staticmethod
    def _sniff_content_type(path: Path) -> str:
        ext = path.suffix.lower()
        return {
            ".mp4": "video/mp4", ".m4a": "audio/mp4", ".mov": "video/quicktime",
            ".wav": "audio/wav", ".mp3": "audio/mpeg", ".ogg": "audio/ogg",
            ".oga": "audio/ogg", ".flac": "audio/flac", ".webm": "video/webm",
        }.get(ext, "application/octet-stream")

    # -- translation -------------------------------------------------------

    def translate_srt(self, srt_text: str, retries: int = 2) -> str:
        """English SRT -> Persian SRT via Think-Fast (free during Early Access)."""
        last_exc: Exception | None = None
        for attempt in range(1, retries + 2):
            try:
                r = requests.post(
                    THINK_ENDPOINT,
                    headers={"Authorization": f"Token {self.api_key}", "Content-Type": "application/json"},
                    json={
                        "model": "think-fast",
                        "messages": [
                            {"role": "system", "content": TRANSLATE_SYSTEM},
                            {"role": "user", "content": srt_text},
                        ],
                    },
                    proxies=self.proxies,
                    timeout=self.timeout,
                )
                if r.status_code == 200:
                    content = r.json()["choices"][0]["message"]["content"]
                    if not content or not content.strip():
                        raise DeepgramError("empty translation from Think-Fast")
                    return content.strip()
                if r.status_code in (401, 403):
                    raise DeepgramError(f"auth failed ({r.status_code}): {self._msg(r)}")
                if r.status_code == 429:
                    raise DeepgramError(f"rate limited (429): {self._msg(r)}")
                raise DeepgramError(f"translate HTTP {r.status_code}: {self._msg(r)}")
            except DeepgramError:
                raise
            except (requests.RequestException, KeyError, TypeError) as exc:
                last_exc = exc
                time.sleep(2 * attempt)
        raise DeepgramError(f"translate failure after retries: {last_exc}")

    def think(self, system: str, user: str, retries: int = 2) -> str:
        """Generic Think-Fast round-trip (custom system/user messages) — used by
        the quality pipeline (two-pass translate + polish)."""
        last_exc: Exception | None = None
        for attempt in range(1, retries + 2):
            try:
                r = requests.post(
                    THINK_ENDPOINT,
                    headers={"Authorization": f"Token {self.api_key}", "Content-Type": "application/json"},
                    json={"model": "think-fast", "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ]},
                    proxies=self.proxies,
                    timeout=self.timeout,
                )
                if r.status_code == 200:
                    content = r.json()["choices"][0]["message"]["content"]
                    if not content or not content.strip():
                        raise DeepgramError("empty response from Think-Fast")
                    return content.strip()
                if r.status_code in (401, 403):
                    raise DeepgramError(f"auth failed ({r.status_code}): {self._msg(r)}")
                if r.status_code == 429:
                    raise DeepgramError(f"rate limited (429): {self._msg(r)}")
                raise DeepgramError(f"think HTTP {r.status_code}: {self._msg(r)}")
            except DeepgramError:
                raise
            except (requests.RequestException, KeyError, TypeError) as exc:
                last_exc = exc
                time.sleep(2 * attempt)
        raise DeepgramError(f"think failure after retries: {last_exc}")

    @staticmethod
    def _msg(r: requests.Response) -> str:
        try:
            return str(r.json().get("err_msg") or r.json().get("message") or r.text[:200])
        except ValueError:
            return r.text[:200]
