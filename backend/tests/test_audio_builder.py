"""Tests for FFprobe validation, FFmpeg slice decode, and timeline WAV assembly."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app.audio_builder import (
    AudioBuildError,
    build_timeline_wav,
    extract_external_audio,
    probe_audio_stream,
)
from app.schemas import ClipSlice, TimelineIssue, TimelineManifest

SAMPLE_AMHARIC = Path(__file__).resolve().parents[2] / "samples" / "amharic_16k.wav"


def _write_tone_wav(
    path: Path,
    duration_s: float,
    freq_hz: float = 440.0,
    amp: float = 0.4,
) -> None:
    sr = 48000
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    wave = (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)
    stereo = np.stack([wave, wave], axis=1)
    sf.write(path, stereo, sr, subtype="PCM_16")


def test_multi_cut_slice_stitching_preserves_silence_gap(tmp_path: Path) -> None:
    src = tmp_path / "src_48k.wav"
    _write_tone_wav(src, duration_s=4.0, freq_hz=440.0, amp=0.5)

    manifest = TimelineManifest(
        sequence_name="GapTest",
        range_mode="in_out",
        range_start_sec=10.0,
        range_end_sec=12.0,
        clips=[
            ClipSlice(
                media_path=str(src),
                track_index=0,
                track_name="A1",
                clip_name="part1",
                timeline_start_sec=10.0,
                timeline_end_sec=10.5,
                source_in_sec=0.2,
                source_out_sec=0.7,
            ),
            ClipSlice(
                media_path=str(src),
                track_index=0,
                track_name="A1",
                clip_name="part2",
                timeline_start_sec=11.0,
                timeline_end_sec=11.5,
                source_in_sec=2.0,
                source_out_sec=2.5,
            ),
        ],
    )
    out_wav = tmp_path / "timeline_16k.wav"
    result = build_timeline_wav(manifest, out_wav)

    assert result.source_origin_sec == 10.0
    assert result.sample_rate == 16000
    assert abs(result.duration_sec - 2.0) < 0.002

    audio, sr = sf.read(out_wav, dtype="float32")
    assert sr == 16000
    assert audio.ndim == 1

    # Segment 1 [0.05..0.45s] has energy; gap [0.55..0.95s] is silent;
    # segment 2 [1.05..1.45s] has energy; tail [1.55..1.95s] is silent.
    seg1_rms = float(np.sqrt(np.mean(audio[int(0.05 * sr) : int(0.45 * sr)] ** 2)))
    gap_rms = float(np.sqrt(np.mean(audio[int(0.55 * sr) : int(0.95 * sr)] ** 2)))
    seg2_rms = float(np.sqrt(np.mean(audio[int(1.05 * sr) : int(1.45 * sr)] ** 2)))
    tail_rms = float(np.sqrt(np.mean(audio[int(1.55 * sr) : int(1.95 * sr)] ** 2)))

    assert seg1_rms > 0.2
    assert gap_rms < 1e-4
    assert seg2_rms > 0.2
    assert tail_rms < 1e-4


def test_overlapping_tracks_warns_and_prevents_clipping(tmp_path: Path) -> None:
    src_a = tmp_path / "a.wav"
    src_b = tmp_path / "b.wav"
    _write_tone_wav(src_a, duration_s=1.0, freq_hz=440.0, amp=0.8)
    _write_tone_wav(src_b, duration_s=1.0, freq_hz=440.0, amp=0.8)

    manifest = TimelineManifest(
        sequence_name="OverlapTest",
        range_start_sec=0.0,
        range_end_sec=1.0,
        clips=[
            ClipSlice(
                media_path=str(src_a),
                track_index=0,
                track_name="A1",
                clip_name="a",
                timeline_start_sec=0.0,
                timeline_end_sec=1.0,
                source_in_sec=0.0,
                source_out_sec=1.0,
            ),
            ClipSlice(
                media_path=str(src_b),
                track_index=1,
                track_name="A2",
                clip_name="b",
                timeline_start_sec=0.2,
                timeline_end_sec=1.0,
                source_in_sec=0.0,
                source_out_sec=0.8,
            ),
        ],
    )
    out_wav = tmp_path / "overlap_16k.wav"
    result = build_timeline_wav(manifest, out_wav)

    assert any(w.code == "OVERLAPPING_TRACKS" for w in result.warnings)
    audio, _ = sf.read(out_wav, dtype="float32")
    assert float(np.max(np.abs(audio))) <= 1.0


def test_blocked_manifest_and_empty_clips_raise(tmp_path: Path) -> None:
    blocked = TimelineManifest(
        sequence_name="Blocked",
        range_start_sec=0.0,
        range_end_sec=5.0,
        status="blocked",
        blockers=[
            TimelineIssue(
                code="NESTED_SEQUENCE",
                track="A1",
                clip_name="SubSeq",
                message="Nested sequence not supported.",
            )
        ],
    )
    with pytest.raises(AudioBuildError) as exc_info:
        build_timeline_wav(blocked, tmp_path / "out.wav")
    assert exc_info.value.blockers[0].code == "NESTED_SEQUENCE"

    empty = TimelineManifest(sequence_name="Empty", range_start_sec=0.0, range_end_sec=5.0)
    with pytest.raises(AudioBuildError) as exc_info2:
        build_timeline_wav(empty, tmp_path / "out.wav")
    assert exc_info2.value.blockers[0].code == "EMPTY_TIMELINE"


def test_missing_media_and_no_audio_stream_raise_blockers(tmp_path: Path) -> None:
    with pytest.raises(AudioBuildError) as missing_exc:
        probe_audio_stream(tmp_path / "does_not_exist.wav", track="A1", clip_name="ghost")
    assert missing_exc.value.blockers[0].code == "OFFLINE_MEDIA"

    silent_mp4 = tmp_path / "video_only.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=black:s=64x64:d=0.5",
            "-c:v",
            "libx264",
            "-loglevel",
            "error",
            str(silent_mp4),
        ],
        check=True,
    )
    with pytest.raises(AudioBuildError) as no_audio_exc:
        probe_audio_stream(silent_mp4, track="A1", clip_name="video_only.mp4")
    assert no_audio_exc.value.blockers[0].code == "NO_AUDIO_STREAM"


def test_corrupted_file_raises_unsupported_codec(tmp_path: Path) -> None:
    bad = tmp_path / "corrupt.wav"
    bad.write_bytes(b"not a real wav file at all")
    with pytest.raises(AudioBuildError) as exc_info:
        probe_audio_stream(bad)
    assert exc_info.value.blockers[0].code == "UNSUPPORTED_CODEC"


@pytest.mark.skipif(not SAMPLE_AMHARIC.exists(), reason="Local sample WAV not present")
def test_extract_external_audio_on_real_sample(tmp_path: Path) -> None:
    out_wav = tmp_path / "ext_16k.wav"
    result = extract_external_audio(SAMPLE_AMHARIC, out_wav)
    assert out_wav.exists()
    assert result.sample_rate == 16000
    assert result.source_origin_sec == 0.0
    assert 59.0 < result.duration_sec < 61.5
