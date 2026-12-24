"""Unit tests for local Whisper CT2, local CTC ONNX, and online Gemini engines."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import soundfile as sf

from app.engines.base import TranscriptionOptions
from app.engines.gemini import (
    GeminiTranscriber,
    _GeminiSegment,
    build_gemini_prompt,
    normalize_chunk_timestamps,
)
from app.engines.local_ctc import LocalCtcTranscriber
from app.engines.local_whisper import LocalWhisperTranscriber
from app.vad import AudioChunk


def _make_wav(path: Path, duration_s: float = 4.0) -> Path:
    audio = np.zeros(int(16000 * duration_s), dtype=np.float32)
    sf.write(path, audio, 16000, subtype="PCM_16")
    return path


def test_local_engines_reject_non_amharic(tmp_path: Path) -> None:
    wav = _make_wav(tmp_path / "a.wav")
    whisper = LocalWhisperTranscriber(tmp_path / "missing_ct2")
    ctc = LocalCtcTranscriber(tmp_path / "missing_onnx")

    for lang in ("ti", "om", "auto"):
        with pytest.raises(ValueError, match="does not support language"):
            whisper.transcribe(wav, TranscriptionOptions(language=lang))
        with pytest.raises(ValueError, match="does not support language"):
            ctc.transcribe(wav, TranscriptionOptions(language=lang))


def test_local_whisper_offsets_segments_and_words(tmp_path: Path) -> None:
    wav = _make_wav(tmp_path / "am.wav", duration_s=10.0)

    class FakeWhisperModel:
        def transcribe(self, audio, **kwargs):
            assert kwargs["language"] == "am"
            assert kwargs["word_timestamps"] is True
            seg = SimpleNamespace(
                start=0.2,
                end=1.4,
                text="ሰላም ናችሁ",
                words=[
                    SimpleNamespace(word="ሰላም", start=0.2, end=0.7),
                    SimpleNamespace(word="ናችሁ", start=0.7, end=1.4),
                ],
            )
            return [seg], None

    progress_events: list[tuple[str, int, int]] = []
    engine = LocalWhisperTranscriber(tmp_path, model_instance=FakeWhisperModel())
    chunks = [AudioChunk(index=0, start=3.0, end=6.0)]
    segs = engine.transcribe(
        wav,
        TranscriptionOptions(language="am"),
        on_progress=lambda msg, cur, tot: progress_events.append((msg, cur, tot)),
        chunks=chunks,
    )
    assert len(segs) == 1
    assert segs[0].start == 3.2
    assert segs[0].end == 4.4
    assert segs[0].words[0].start == 3.2
    assert segs[0].words[1].end == 4.4
    assert progress_events == [("transcribing 1/1", 1, 1)]


def test_local_ctc_runs_via_onnx_interface(tmp_path: Path) -> None:
    wav = _make_wav(tmp_path / "am.wav", duration_s=6.0)

    class FakeInput:
        name = "input_features"

    class FakeSession:
        def get_inputs(self):
            return [FakeInput()]

        def run(self, outputs, inputs):
            assert outputs == ["logits"]
            assert "input_features" in inputs
            return [np.array([[[0.1, 0.9], [0.8, 0.2]]], dtype=np.float32)]

    class FakeProcessor:
        def __call__(self, audio, sampling_rate, return_tensors):
            assert sampling_rate == 16000
            assert return_tensors == "np"
            return {"input_features": np.zeros((1, 4, 2), dtype=np.float32)}

        def batch_decode(self, pred_ids):
            return ["እንደምን አላችሁ"]

    engine = LocalCtcTranscriber(tmp_path, session=FakeSession(), processor=FakeProcessor())
    chunks = [AudioChunk(index=0, start=1.5, end=4.5)]
    segs = engine.transcribe(wav, TranscriptionOptions(language="am"), chunks=chunks)
    assert len(segs) == 1
    assert segs[0].start == 1.5
    assert segs[0].end == 4.5
    assert segs[0].text == "እንደምን አላችሁ"


def test_gemini_prompt_directives_and_loanword_toggle() -> None:
    p_am_on = build_gemini_prompt("am", keep_english_loanwords=True, chunk_duration_s=120.5)
    assert "Fidäl" in p_am_on
    assert "Latin script" in p_am_on
    assert "120.5 seconds long" in p_am_on

    p_ti_off = build_gemini_prompt("ti", keep_english_loanwords=False)
    assert "Tigrinya" in p_ti_off
    assert "Transliterate" in p_ti_off

    p_om = build_gemini_prompt("om", keep_english_loanwords=True)
    assert "Qubee" in p_om
    assert "glottal stops" in p_om


def test_gemini_chunk_timestamp_rescaling_and_clamping() -> None:
    # Systematic drift >5%: 140s returned for a 100s chunk -> proportionally rescaled to [0, 100]
    drifted = [
        _GeminiSegment(start_sec=0.0, end_sec=70.0, text="part 1"),
        _GeminiSegment(start_sec=70.0, end_sec=140.0, text="part 2"),
    ]
    rescaled = normalize_chunk_timestamps(drifted, chunk_duration_s=100.0)
    assert len(rescaled) == 2
    assert rescaled[0].start == 0.0
    assert rescaled[0].end == 50.0
    assert rescaled[1].start == 50.0
    assert rescaled[1].end == 100.0

    # Minor overshoot <=5%: clamped directly without rescaling earlier cues
    slight = [
        _GeminiSegment(start_sec=0.0, end_sec=50.0, text="part 1"),
        _GeminiSegment(start_sec=50.0, end_sec=103.0, text="part 2"),
    ]
    clamped = normalize_chunk_timestamps(slight, chunk_duration_s=100.0)
    assert clamped[0].end == 50.0
    assert clamped[1].end == 100.0


def test_gemini_default_chunk_window_is_tight() -> None:
    engine = GeminiTranscriber(api_key="dummy")
    assert engine.target_chunk_s == 120.0
    assert engine.max_single_chunk_s == 150.0
    assert engine.overlap_s == 6.0


def test_gemini_retries_transient_503_and_succeeds(tmp_path: Path) -> None:
    wav = _make_wav(tmp_path / "retry.wav", duration_s=4.0)
    attempts = 0
    progress_msgs: list[str] = []

    class FakeFiles:
        def upload(self, file):
            return SimpleNamespace(name="files/retry_1")

        def delete(self, name):
            pass

    class FakeModelsFlaky:
        def generate_content(self, model, contents, config):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("503 UNAVAILABLE: temporary spike")
            payload = config.response_schema(
                detected_language="ti",
                segments=[{"start_sec": 0.2, "end_sec": 1.5, "text": "ሰላም"}],
            )
            return SimpleNamespace(parsed=payload, text="")

    engine = GeminiTranscriber(
        api_key="dummy",
        client=SimpleNamespace(files=FakeFiles(), models=FakeModelsFlaky()),
        max_retries=2,
        retry_base_delay_s=0.0,
    )
    segs = engine.transcribe(
        wav,
        TranscriptionOptions(language="ti"),
        on_progress=lambda msg, _c, _t: progress_msgs.append(msg),
        chunks=[AudioChunk(index=0, start=0.0, end=4.0)],
    )
    assert attempts == 2
    assert len(segs) == 1
    assert any("retrying" in m for m in progress_msgs)


def test_gemini_cleans_up_uploaded_files_on_success_and_error(tmp_path: Path) -> None:
    wav = _make_wav(tmp_path / "om.wav", duration_s=10.0)
    deleted: list[str] = []
    call_count = 0

    class FakeFiles:
        def upload(self, file):
            nonlocal call_count
            call_count += 1
            return SimpleNamespace(name=f"files/mock_{call_count}")

        def delete(self, name):
            deleted.append(name)

    class FakeModelsOk:
        def generate_content(self, model, contents, config):
            assert model == "gemini-3.5-flash-lite"
            payload = config.response_schema(
                detected_language="om",
                segments=[{"start_sec": 0.5, "end_sec": 2.0, "text": "Baga nagaan dhuftan"}],
            )
            return SimpleNamespace(parsed=payload, text="")

    client_ok = SimpleNamespace(files=FakeFiles(), models=FakeModelsOk())
    engine_ok = GeminiTranscriber(api_key="dummy", client=client_ok)
    segs = engine_ok.transcribe(
        wav,
        TranscriptionOptions(language="om"),
        chunks=[AudioChunk(index=0, start=2.0, end=8.0)],
    )
    assert len(segs) == 1
    assert segs[0].start == 2.5
    assert segs[0].end == 4.0
    assert engine_ok.last_detected_language == "om"
    assert deleted == ["files/mock_1"]

    class FakeModelsFail:
        def generate_content(self, model, contents, config):
            raise RuntimeError("simulated API failure")

    client_fail = SimpleNamespace(files=FakeFiles(), models=FakeModelsFail())
    engine_fail = GeminiTranscriber(api_key="dummy", client=client_fail)
    with pytest.raises(RuntimeError, match="simulated API failure"):
        engine_fail.transcribe(
            wav,
            TranscriptionOptions(language="ti"),
            chunks=[AudioChunk(index=0, start=0.0, end=5.0)],
        )
    assert deleted == ["files/mock_1", "files/mock_2"]
