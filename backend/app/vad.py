"""PyTorch-free Silero VAD (ONNX) speech chunking and overlap-aware segment stitching."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf
from faster_whisper.vad import VadOptions, get_speech_timestamps

from app.schemas import CaptionSegment, WordTiming


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """Time span within a 16kHz timeline WAV sent to a transcription engine."""

    index: int
    start: float
    end: float
    overlap_start: float = 0.0
    overlap_end: float = 0.0

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def _load_mono_16k(audio_or_path: np.ndarray | str | Path, sample_rate: int = 16000) -> np.ndarray:
    if isinstance(audio_or_path, np.ndarray):
        audio = np.asarray(audio_or_path, dtype=np.float32)
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        return audio

    audio, sr = sf.read(Path(audio_or_path), dtype="float32")
    if sr != sample_rate:
        raise ValueError(f"Expected {sample_rate}Hz WAV input for VAD, got {sr}Hz")
    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    return audio


def detect_speech_segments(
    audio_or_path: np.ndarray | str | Path,
    *,
    sample_rate: int = 16000,
    threshold: float = 0.45,
    min_speech_duration_ms: int = 250,
    min_silence_duration_ms: int = 350,
    speech_pad_ms: int = 150,
    max_speech_duration_s: float = 15.0,
) -> list[AudioChunk]:
    """Detect speech utterance chunks (<= max_speech_duration_s) via Silero VAD ONNX."""
    audio = _load_mono_16k(audio_or_path, sample_rate=sample_rate)
    if len(audio) == 0:
        return []

    opts = VadOptions(
        threshold=threshold,
        min_speech_duration_ms=min_speech_duration_ms,
        min_silence_duration_ms=min_silence_duration_ms,
        speech_pad_ms=speech_pad_ms,
        max_speech_duration_s=max_speech_duration_s,
    )
    raw = get_speech_timestamps(audio, vad_options=opts, sampling_rate=sample_rate)
    return [
        AudioChunk(
            index=idx,
            start=round(ts["start"] / float(sample_rate), 3),
            end=round(ts["end"] / float(sample_rate), 3),
        )
        for idx, ts in enumerate(raw)
        if ts["end"] > ts["start"]
    ]


def _pick_split_point(
    target_sec: float,
    silence_midpoints: list[float],
    min_sec: float,
    max_sec: float,
) -> float:
    """Choose the silence midpoint closest to target_sec inside [min_sec, max_sec]."""
    candidates = [p for p in silence_midpoints if min_sec <= p <= max_sec]
    if not candidates:
        return target_sec
    return min(candidates, key=lambda p: abs(p - target_sec))


def plan_online_chunks(
    audio_or_path: np.ndarray | str | Path,
    *,
    target_chunk_s: float = 420.0,
    max_single_chunk_s: float = 480.0,
    overlap_s: float = 10.0,
    sample_rate: int = 16000,
    speech_chunks: list[AudioChunk] | None = None,
) -> list[AudioChunk]:
    """Split long audio near target_chunk_s silence boundaries with overlap for online Gemini."""
    audio = _load_mono_16k(audio_or_path, sample_rate=sample_rate)
    duration = len(audio) / float(sample_rate)
    if duration <= 0.0:
        return []
    if duration <= max_single_chunk_s:
        return [AudioChunk(index=0, start=0.0, end=round(duration, 3))]

    detected = (
        speech_chunks
        if speech_chunks is not None
        else detect_speech_segments(audio, sample_rate=sample_rate)
    )
    silence_midpoints = [
        round((prev.end + curr.start) / 2.0, 3)
        for prev, curr in zip(detected, detected[1:], strict=False)
        if curr.start > prev.end
    ]

    half_overlap = overlap_s / 2.0
    boundaries: list[float] = [0.0]
    cursor = 0.0
    while duration - cursor > max_single_chunk_s:
        target = cursor + target_chunk_s
        min_pt = cursor + target_chunk_s * 0.7
        max_pt = min(duration - 30.0, cursor + max_single_chunk_s)
        split = _pick_split_point(target, silence_midpoints, min_pt, max_pt)
        boundaries.append(round(split, 3))
        cursor = split
    boundaries.append(round(duration, 3))

    planned: list[AudioChunk] = []
    for idx in range(len(boundaries) - 1):
        core_start = boundaries[idx]
        core_end = boundaries[idx + 1]
        has_prev = idx > 0
        has_next = idx < len(boundaries) - 2
        win_start = max(0.0, core_start - (half_overlap if has_prev else 0.0))
        win_end = min(duration, core_end + (half_overlap if has_next else 0.0))
        planned.append(
            AudioChunk(
                index=idx,
                start=round(win_start, 3),
                end=round(win_end, 3),
                overlap_start=round(core_start - win_start, 3) if has_prev else 0.0,
                overlap_end=round(win_end - core_end, 3) if has_next else 0.0,
            )
        )
    return planned


def stitch_chunk_segments(
    chunk_results: list[tuple[AudioChunk, list[CaptionSegment]]],
    *,
    dedupe_tolerance_s: float = 0.5,
) -> list[CaptionSegment]:
    """Offset chunk-relative segments into timeline coordinates and drop overlap duplicates."""
    stitched: list[CaptionSegment] = []

    for chunk, segments in sorted(chunk_results, key=lambda item: item[0].start):
        keep_from = chunk.start + chunk.overlap_start
        keep_until = chunk.end - chunk.overlap_end

        for seg in segments:
            text = seg.text.strip()
            if not text:
                continue

            abs_start = max(0.0, round(chunk.start + seg.start, 3))
            abs_end = max(abs_start, round(chunk.start + seg.end, 3))
            midpoint = (abs_start + abs_end) / 2.0

            # Drop cues whose midpoint belongs to the adjacent chunk's core region
            if chunk.overlap_start > 0.0 and midpoint < keep_from:
                continue
            if chunk.overlap_end > 0.0 and midpoint >= keep_until:
                continue

            # Guard against duplicate cues right on a boundary
            if stitched:
                prev = stitched[-1]
                if (
                    prev.text == text
                    and abs(abs_start - prev.start) <= dedupe_tolerance_s
                ):
                    continue
                if abs_start < prev.end:
                    # Keep timestamps strictly monotonic without dropping speech text
                    abs_start = round(prev.end, 3)
                    abs_end = max(abs_start, abs_end)

            abs_words = []
            for w in seg.words:
                w_start = max(0.0, round(chunk.start + w.start, 3))
                w_end = max(w_start, round(chunk.start + w.end, 3))
                abs_words.append(WordTiming(word=w.word, start=w_start, end=w_end))

            stitched.append(
                CaptionSegment(
                    id=len(stitched) + 1,
                    start=abs_start,
                    end=abs_end,
                    text=text,
                    lines=list(seg.lines),
                    confidence=seg.confidence,
                    words=abs_words,
                )
            )

    return stitched
