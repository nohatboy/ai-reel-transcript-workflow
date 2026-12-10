"""Deepgram speech-to-text (nova-3) + Think-Fast translation tool.

Two capabilities, one API key:
1. transcribe()  — pre-recorded STT, word-level timestamps, builds SRT/VTT.
2. translate_srt() — Think-Fast LLM, English SRT -> colloquial Persian SRT.

Accounts live in the dashboard DB (table deepgram_accounts); the CLI and the
worker both resolve keys from there, or accept an explicit --key.
"""

from .client import DeepgramClient, DeepgramError
from .models import Transcript, Utterance

__all__ = ["DeepgramClient", "DeepgramError", "Transcript", "Utterance"]
__version__ = "0.1.0"
