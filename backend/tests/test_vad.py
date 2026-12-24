"""Tests for Silero VAD ONNX chunking and overlap-aware segment stitching."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.schemas import CaptionSegment, WordTiming
from app.vad import (
    AudioChunk,
    detect_speech_segments,
    plan_online_chunks,
    stitch_chunk_segments,
)

SAMPLE_AMHARIC = Path(__file__).resolve().parents[2] / "samples" / "amharic_16k.wav"


def test_detect_speech_segments_empty_and_silence() -> None:
    assert detect_speech_segments(np.zeros(0, dtype=np.float32)) == []
    assert detect_speech_segments(np.zeros(16000 * 2, dtype=np.float32)) == []


@pytest.mark.skipif(not SAMPLE_AMHARIC.exists(), reason="Local sample WAV not present")
def test_detect_speech_segments_on_real_amharic_sample() -> None:
    chunks = detect_speech_segments(SAMPLE_AMHARIC, max_speech_duration_s=15.0)
    assert len(chunks) > 0
    for prev, curr in zip(chunks, chunks[1:], strict=False):
        assert prev.end <= curr.start + 0.001
    for ch in chunks:
        assert 0.0 <= ch.start < ch.end
        assert ch.duration <= 15.1


def test_plan_online_chunks_short_audio_returns_single_chunk() -> None:
    short = np.zeros(16000 * 60, dtype=np.float32)
    chunks = plan_online_chunks(short, max_single_chunk_s=480.0)
    assert len(chunks) == 1
    assert chunks[0].start == 0.0
    assert chunks[0].end == 60.0
    assert chunks[0].overlap_start == 0.0
    assert chunks[0].overlap_end == 0.0


def test_plan_online_chunks_long_audio_splits_with_overlap() -> None:
    duration_s = 1200  # 20 minutes
    long_audio = np.zeros(16000 * duration_s, dtype=np.float32)
    # Synthetic silence midpoints near 425s and 845s
    fake_speech = [
        AudioChunk(index=0, start=0.0, end=424.0),
        AudioChunk(index=1, start=426.0, end=844.0),
        AudioChunk(index=2, start=846.0, end=1200.0),
    ]
    chunks = plan_online_chunks(
        long_audio,
        target_chunk_s=420.0,
        max_single_chunk_s=480.0,
        overlap_s=10.0,
        speech_chunks=fake_speech,
    )
    assert len(chunks) == 3
    # Splits snapped to silence midpoints 425.0 and 845.0 with +/-5s overlap
    assert chunks[0].start == 0.0
    assert chunks[0].end == 430.0
    assert chunks[0].overlap_end == 5.0
    assert chunks[1].start == 420.0
    assert chunks[1].overlap_start == 5.0
    assert chunks[1].end == 850.0
    assert chunks[1].overlap_end == 5.0
    assert chunks[2].start == 840.0
    assert chunks[2].overlap_start == 5.0
    assert chunks[2].end == 1200.0


def test_stitch_chunk_segments_offsets_and_deduplicates_overlap() -> None:
    c0 = AudioChunk(index=0, start=0.0, end=105.0, overlap_start=0.0, overlap_end=5.0)
    c1 = AudioChunk(index=1, start=95.0, end=200.0, overlap_start=5.0, overlap_end=0.0)

    c0_segs = [
        CaptionSegment(
            id=1,
            start=10.0,
            end=12.0,
            text="ሰላም",
            words=[WordTiming(word="ሰላም", start=10.0, end=12.0)],
        ),
        # Inside core of chunk 0 (midpoint 98.5 < 100.0) -> KEEP
        CaptionSegment(id=2, start=97.5, end=99.5, text="ድንበር ላይ"),
        # Inside overlap owned by chunk 1 (midpoint 102.0 >= 100.0) -> DROP
        CaptionSegment(id=3, start=101.0, end=103.0, text="ሁለተኛ ክፍል"),
    ]
    c1_segs = [
        # Inside overlap owned by chunk 0 (abs midpoint 98.5 < 100.0) -> DROP
        CaptionSegment(id=1, start=2.5, end=4.5, text="ድንበር ላይ"),
        # Inside core of chunk 1 (abs start 101.0, abs end 103.0) -> KEEP
        CaptionSegment(
            id=2,
            start=6.0,
            end=8.0,
            text="ሁለተኛ ክፍል",
            words=[WordTiming(word="ሁለተኛ", start=6.0, end=7.0)],
        ),
    ]

    stitched = stitch_chunk_segments([(c0, c0_segs), (c1, c1_segs)])
    assert [s.id for s in stitched] == [1, 2, 3]
    assert [s.text for s in stitched] == ["ሰላም", "ድንበር ላይ", "ሁለተኛ ክፍል"]
    assert abs(stitched[2].start - 101.0) <= 0.001
    assert abs(stitched[2].end - 103.0) <= 0.001
    assert abs(stitched[2].words[0].start - 101.0) <= 0.001
    assert abs(stitched[2].words[0].end - 102.0) <= 0.001
