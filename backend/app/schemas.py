"""Unified Pydantic schemas shared across all NLE adapters and transcription engines."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, model_validator

LanguageCode = Literal["am", "ti", "om", "auto"]
EngineChoice = Literal["auto_local", "local_whisper", "local_ctc", "gemini"]
PreflightStatus = Literal["ok", "warn", "blocked"]
RangeMode = Literal["in_out", "entire"]


class TimelineIssue(BaseModel):
    """Structured blocker or warning produced during timeline/audio preflight."""

    code: str
    track: str = ""
    clip_name: str = ""
    timecode: str = ""
    message: str


class ClipSlice(BaseModel):
    """Single enabled audio clip slice mapped from source media to sequence time."""

    media_path: str
    track_index: int = Field(ge=0)
    track_name: str
    clip_name: str
    timeline_start_sec: float = Field(ge=0.0)
    timeline_end_sec: float = Field(gt=0.0)
    source_in_sec: float = Field(ge=0.0)
    source_out_sec: float = Field(gt=0.0)
    has_effects: bool = False

    @model_validator(mode="after")
    def _validate_ranges(self) -> ClipSlice:
        if self.timeline_end_sec <= self.timeline_start_sec:
            raise ValueError("timeline_end_sec must be greater than timeline_start_sec")
        if self.source_out_sec <= self.source_in_sec:
            raise ValueError("source_out_sec must be greater than source_in_sec")
        return self

    @property
    def timeline_duration_sec(self) -> float:
        return self.timeline_end_sec - self.timeline_start_sec

    @property
    def source_duration_sec(self) -> float:
        return self.source_out_sec - self.source_in_sec


class TimelineManifest(BaseModel):
    """Timeline audio description emitted by premiere.jsx (or future NLE adapters)."""

    sequence_name: str
    range_mode: RangeMode = "entire"
    track_filter: str = "all_unmuted"
    range_start_sec: float = Field(ge=0.0)
    range_end_sec: float = Field(gt=0.0)
    status: PreflightStatus = "ok"
    blockers: list[TimelineIssue] = Field(default_factory=list)
    warnings: list[TimelineIssue] = Field(default_factory=list)
    clips: list[ClipSlice] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_bounds(self) -> TimelineManifest:
        if self.range_end_sec <= self.range_start_sec:
            raise ValueError("range_end_sec must be greater than range_start_sec")
        return self

    @property
    def duration_sec(self) -> float:
        return self.range_end_sec - self.range_start_sec


class WordTiming(BaseModel):
    """Optional word-level timing for v1.1 After Effects kinetic captions."""

    word: str
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)

    @model_validator(mode="after")
    def _validate_word_range(self) -> WordTiming:
        if self.end < self.start:
            raise ValueError("WordTiming end must be >= start")
        return self


class CaptionSegment(BaseModel):
    """Single subtitle cue relative to source_origin_sec."""

    id: int = Field(ge=1)
    start: float = Field(ge=0.0)
    end: float = Field(ge=0.0)
    text: str
    lines: list[str] = Field(default_factory=list)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)
    words: list[WordTiming] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_cue_range(self) -> CaptionSegment:
        if self.end < self.start:
            raise ValueError("CaptionSegment end must be >= start")
        return self


class TranscriptDocument(BaseModel):
    """Standardized transcript JSON emitted alongside UTF-8 BOM .srt and .vtt."""

    version: str = "1.0"
    language: str
    engine: str
    source_origin_sec: float = Field(ge=0.0)
    duration_sec: float = Field(ge=0.0)
    segments: list[CaptionSegment] = Field(default_factory=list)


class TranscribeRequest(BaseModel):
    """Payload accepted by POST /transcribe."""

    timeline_manifest: TimelineManifest | None = None
    external_audio_path: str | None = None
    language: LanguageCode = "am"
    engine: EngineChoice = "auto_local"
    keep_english_loanwords: bool = True
    strip_trailing_ethiopic_period: bool = True
    cpl_override: int | None = Field(default=None, ge=16, le=80)

    @model_validator(mode="after")
    def _validate_source(self) -> TranscribeRequest:
        has_manifest = self.timeline_manifest is not None
        has_external = bool(self.external_audio_path and self.external_audio_path.strip())
        if has_manifest == has_external:
            raise ValueError("Provide exactly one of timeline_manifest or external_audio_path")
        return self


class AudioBuildResult(BaseModel):
    """Result returned by audio_builder after producing a 16kHz mono PCM WAV."""

    model_config = {"arbitrary_types_allowed": True}

    wav_path: Path
    duration_sec: float = Field(ge=0.0)
    source_origin_sec: float = Field(ge=0.0)
    sample_rate: int = 16000
    warnings: list[TimelineIssue] = Field(default_factory=list)
