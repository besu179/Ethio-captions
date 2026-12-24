"""Tests for unified Pydantic schemas."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.schemas import (
    CaptionSegment,
    ClipSlice,
    TimelineManifest,
    TranscribeRequest,
    TranscriptDocument,
    WordTiming,
)


def test_clip_slice_rejects_inverted_bounds() -> None:
    with pytest.raises(ValidationError):
        ClipSlice(
            media_path="a.wav",
            track_index=0,
            track_name="A1",
            clip_name="a",
            timeline_start_sec=5.0,
            timeline_end_sec=4.0,
            source_in_sec=0.0,
            source_out_sec=1.0,
        )


def test_transcribe_request_requires_exactly_one_source() -> None:
    manifest = TimelineManifest(
        sequence_name="Seq",
        range_start_sec=0.0,
        range_end_sec=10.0,
    )
    with pytest.raises(ValidationError):
        TranscribeRequest()
    with pytest.raises(ValidationError):
        TranscribeRequest(timeline_manifest=manifest, external_audio_path="a.wav")

    ok = TranscribeRequest(external_audio_path="a.wav", language="om", engine="gemini")
    assert ok.keep_english_loanwords is True
    assert ok.strip_trailing_ethiopic_period is True


def test_transcript_document_round_trip_with_optional_words() -> None:
    seg_no_words = CaptionSegment(id=1, start=0.0, end=1.5, text="ሰላም")
    assert seg_no_words.words == []

    doc = TranscriptDocument(
        language="am",
        engine="local_whisper",
        source_origin_sec=12.5,
        duration_sec=3.0,
        segments=[
            CaptionSegment(
                id=1,
                start=0.4,
                end=1.2,
                text="ሰላም ናችሁ",
                lines=["ሰላም ናችሁ"],
                confidence=0.92,
                words=[
                    WordTiming(word="ሰላም", start=0.4, end=0.8),
                    WordTiming(word="ናችሁ", start=0.8, end=1.2),
                ],
            )
        ],
    )
    loaded = TranscriptDocument.model_validate_json(doc.model_dump_json())
    assert loaded.source_origin_sec == 12.5
    assert loaded.segments[0].words[1].word == "ናችሁ"
