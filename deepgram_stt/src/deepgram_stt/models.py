"""Small, serializable result containers."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Utterance:
    start: float
    end: float
    transcript: str
    confidence: float = 1.0


@dataclass
class Transcript:
    duration: float
    utterances: list[Utterance] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(u.transcript.strip() for u in self.utterances)
