"""Abstract base interface shared by local and online transcription engines."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.schemas import CaptionSegment, LanguageCode

ProgressCallback = Callable[[str, int, int], None]


class TranscriptionCancelledError(RuntimeError):
    """Raised when a user cancels an active transcription job."""


@dataclass(frozen=True, slots=True)
class TranscriptionOptions:
    """Engine-agnostic runtime options for a transcription job."""

    language: LanguageCode = "am"
    keep_english_loanwords: bool = True
    strip_trailing_ethiopic_period: bool = True
    sample_rate: int = 16000
    is_cancelled: Callable[[], bool] | None = None


class BaseTranscriber(ABC):
    """Common contract for all EthioCaptions ASR backends."""

    name: str
    supported_languages: tuple[str, ...]

    @abstractmethod
    def transcribe(
        self,
        audio_path: Path,
        options: TranscriptionOptions,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[CaptionSegment]:
        """Transcribe a 16kHz mono PCM WAV and return timeline-relative segments."""

    def _check_language(self, language: str) -> None:
        if language not in self.supported_languages:
            supported = ", ".join(self.supported_languages)
            raise ValueError(
                f"Engine '{self.name}' does not support language '{language}'. "
                f"Supported: {supported}."
            )
