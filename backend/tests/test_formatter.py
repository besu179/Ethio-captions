"""Tests for script-aware line wrapping, timing hygiene, and BOM SRT/VTT/JSON writers."""

from __future__ import annotations

from pathlib import Path

from app.formatter import (
    apply_ethiopic_punctuation,
    format_segments,
    format_srt_timestamp,
    format_vtt_timestamp,
    wrap_lines,
    write_json,
    write_srt,
    write_vtt,
)
from app.schemas import CaptionSegment, TranscriptDocument, WordTiming


def test_ethiopic_punctuation_default_strips_only_trailing_period() -> None:
    text = "[AMH]ዛሬ ስለ ቴክኖሎጂ፣ እና ስለ ቪዲዮ ኤዲቲንግ እንወያያለን።"
    from app.formatter import normalize_text

    assert normalize_text(text) == "ዛሬ ስለ ቴክኖሎጂ፣ እና ስለ ቪዲዮ ኤዲቲንግ እንወያያለን።"
    text = normalize_text(text)
    assert apply_ethiopic_punctuation(text, strip_trailing_period=True) == (
        "ዛሬ ስለ ቴክኖሎጂ፣ እና ስለ ቪዲዮ ኤዲቲንግ እንወያያለን"
    )
    assert apply_ethiopic_punctuation(text, strip_trailing_period=False) == text

    # Mid-sentence ። stays intact
    multi = "ሰላም። እንዴት ናችሁ።"
    assert apply_ethiopic_punctuation(multi, strip_trailing_period=True) == "ሰላም። እንዴት ናችሁ"


def test_ethiopic_wrap_prefers_punctuation_and_respects_cpl() -> None:
    text = "ሰላም እንዴት ናችሁ፣ ዛሬ ስለ ኢትዮጵያ ቋንቋዎች እና ቴክኖሎጂ እንወያያለን።"
    lines = wrap_lines(text, language="am")
    assert len(lines) == 2
    assert all(len(line) <= 36 for line in lines)
    # Break right after Ethiopic comma ፣ when balanced
    assert lines[0].endswith("፣") or lines[1].startswith("ዛሬ")


def test_qubee_wrap_keeps_digraphs_and_apostrophes_intact() -> None:
    text = (
        "Baga nagaan dhuftan har'a waa'ee teeknooloojii fi "
        "afaan Oromoo waliin dubbachuu barbaanna"
    )
    lines = wrap_lines(text, language="om")
    assert len(lines) >= 2
    assert all(len(line) <= 42 for line in lines)
    joined_tokens = " ".join(lines).split(" ")
    assert joined_tokens == text.split(" ")
    for token in ("har'a", "waa'ee", "dubbachuu", "dhuftan"):
        assert any(token in line.split(" ") for line in lines)


def test_format_segments_splits_long_cues_and_enforces_hygiene() -> None:
    long_seg = CaptionSegment(
        id=1,
        start=0.0,
        end=9.0,
        text=" ".join(["word"] * 12),
        words=[
            WordTiming(word="word", start=i * 0.75, end=(i + 1) * 0.75) for i in range(12)
        ],
    )
    short_seg = CaptionSegment(id=2, start=9.01, end=9.2, text="አዎ።")

    out = format_segments(
        [long_seg, short_seg],
        language="am",
        strip_trailing_ethiopic_period=True,
        max_duration_s=5.0,
        min_duration_s=0.9,
        min_gap_s=0.04,
    )
    assert len(out) >= 3
    # Monotonic non-overlapping with >= 40ms gap
    for prev, curr in zip(out, out[1:], strict=False):
        assert curr.start >= prev.end + 0.039
    # Last cue trailing ። stripped and extended to min_duration_s
    assert out[-1].text == "አዎ"
    assert (out[-1].end - out[-1].start) >= 0.899
    # Sequential ids
    assert [s.id for s in out] == list(range(1, len(out) + 1))


def test_timestamps_and_writers_emit_utf8_bom_srt(tmp_path: Path) -> None:
    assert format_srt_timestamp(3661.234) == "01:01:01,234"
    assert format_vtt_timestamp(3661.234) == "01:01:01.234"

    segs = [
        CaptionSegment(
            id=1,
            start=0.4,
            end=2.1,
            text="ሰላም እንዴት ናችሁ",
            lines=["ሰላም", "እንዴት ናችሁ"],
        )
    ]
    srt_path = write_srt(segs, tmp_path / "captions.srt")
    raw_bytes = srt_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    decoded = raw_bytes.decode("utf-8-sig")
    assert "00:00:00,400 --> 00:00:02,100" in decoded
    assert "ሰላም\nእንዴት ናችሁ" in decoded

    vtt_path = write_vtt(segs, tmp_path / "captions.vtt")
    vtt_text = vtt_path.read_text(encoding="utf-8")
    assert vtt_text.startswith("WEBVTT\n")
    assert "00:00:00.400 --> 00:00:02.100" in vtt_text

    doc = TranscriptDocument(
        language="am",
        engine="local_whisper",
        source_origin_sec=5.0,
        duration_sec=2.1,
        segments=segs,
    )
    json_path = write_json(doc, tmp_path / "captions.json")
    loaded = TranscriptDocument.model_validate_json(json_path.read_text(encoding="utf-8"))
    assert loaded.source_origin_sec == 5.0
    assert loaded.segments[0].lines == ["ሰላም", "እንዴት ናችሁ"]
