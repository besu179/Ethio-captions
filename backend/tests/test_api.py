"""Integration tests for FastAPI backend endpoints, SSE job streaming, and config helpers."""

from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import soundfile as sf
from fastapi.testclient import TestClient

from app.config import find_free_port, is_pid_alive
from app.engines.base import BaseTranscriber, ProgressCallback, TranscriptionOptions
from app.main import create_app
from app.schemas import CaptionSegment, TimelineIssue, TimelineManifest, WordTiming


class FakeTranscriber(BaseTranscriber):
    name = "local_whisper"
    supported_languages = ("am", "ti", "om", "auto")
    last_detected_language = "am"

    def transcribe(
        self,
        audio_path: Path,
        options: TranscriptionOptions,
        *,
        on_progress: ProgressCallback | None = None,
    ) -> list[CaptionSegment]:
        assert audio_path.exists()
        if on_progress:
            on_progress("transcribing 1/1", 1, 1)
        return [
            CaptionSegment(
                id=1,
                start=0.2,
                end=1.8,
                text="ሰላም እንዴት ናችሁ።",
                words=[
                    WordTiming(word="ሰላም", start=0.2, end=0.7),
                    WordTiming(word="እንዴት", start=0.7, end=1.2),
                    WordTiming(word="ናችሁ።", start=1.2, end=1.8),
                ],
            )
        ]


def _make_client(tmp_path: Path, *, extra_model_dirs: list[Path] | None = None) -> TestClient:
    app = create_app(
        data_dir=tmp_path / "appdata",
        extra_model_dirs=extra_model_dirs or [],
        use_keyring=False,
        parent_pid=os.getpid(),
        engine_factory=lambda *args: FakeTranscriber(),
    )
    return TestClient(app)


def _parse_sse_events(raw_body: str) -> list[dict[str, object]]:
    events: list[dict[str, object]] = []
    for block in raw_body.split("\n\n"):
        line = block.strip()
        if line.startswith("data:"):
            events.append(json.loads(line[5:].strip()))
    return events


def test_health_and_hardware(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["parent_pid"] == os.getpid()

    hw = client.get("/hardware")
    assert hw.status_code == 200
    data = hw.json()
    assert data["cpu_cores"] >= 1
    assert data["recommended_local_engine"] in ("local_whisper", "local_ctc")


def test_settings_never_exposes_raw_api_key(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    assert client.get("/settings").json()["has_api_key"] is False

    secret = "test-secret-key-12345"
    res = client.put(
        "/settings",
        json={
            "gemini_api_key": secret,
            "keep_english_loanwords": False,
            "default_ethiopic_cpl": 34,
        },
    )
    assert res.status_code == 200
    assert secret not in res.text
    payload = res.json()
    assert payload["has_api_key"] is True
    assert payload["keep_english_loanwords"] is False
    assert payload["default_ethiopic_cpl"] == 34

    cleared = client.put("/settings", json={"clear_api_key": True})
    assert cleared.status_code == 200
    assert cleared.json()["has_api_key"] is False


def test_models_detects_ready_directory(tmp_path: Path) -> None:
    extra = tmp_path / "extra_models"
    whisper_dir = extra / "shook-medium-amharic-2k-ct2-fp16"
    whisper_dir.mkdir(parents=True)
    (whisper_dir / "model.bin").write_bytes(b"ok")

    client = _make_client(tmp_path, extra_model_dirs=[extra])
    models = {m["engine_name"]: m for m in client.get("/models").json()}
    assert models["local_whisper"]["status"] == "ready"
    assert models["local_ctc"]["status"] == "not_installed"


def test_transcribe_validation_and_sse_lifecycle(tmp_path: Path) -> None:
    client = _make_client(tmp_path)

    # Reject blocked timeline manifest
    blocked_manifest = TimelineManifest(
        sequence_name="BadSeq",
        range_start_sec=0.0,
        range_end_sec=5.0,
        status="blocked",
        blockers=[
            TimelineIssue(
                code="SPEED_MODIFIED",
                track="A1",
                clip_name="Clip1",
                message="Clip speed is 1.5x.",
            )
        ],
    )
    res_blocked = client.post(
        "/transcribe",
        json={
            "timeline_manifest": blocked_manifest.model_dump(),
            "language": "am",
            "engine": "local_whisper",
        },
    )
    assert res_blocked.status_code == 400
    assert res_blocked.json()["detail"]["blockers"][0]["code"] == "SPEED_MODIFIED"

    # Reject local offline engine on non-Amharic
    wav = tmp_path / "sample.wav"
    sf.write(wav, np.zeros(16000 * 2, dtype=np.float32), 16000, subtype="PCM_16")
    res_lang = client.post(
        "/transcribe",
        json={"external_audio_path": str(wav), "language": "om", "engine": "local_ctc"},
    )
    assert res_lang.status_code == 400

    # Happy-path transcription + SSE done event
    start = client.post(
        "/transcribe",
        json={
            "external_audio_path": str(wav),
            "language": "am",
            "engine": "local_whisper",
            "strip_trailing_ethiopic_period": True,
        },
    )
    assert start.status_code == 200
    job_id = start.json()["job_id"]

    sse_res = client.get(f"/jobs/{job_id}/events")
    assert sse_res.status_code == 200
    events = _parse_sse_events(sse_res.text)
    assert len(events) >= 1
    final = events[-1]
    assert final["status"] == "done"
    result = final["result"]
    assert result["language"] == "am"
    assert len(result["segments"]) == 1
    assert result["segments"][0]["text"] == "ሰላም እንዴት ናችሁ"
    assert len(result["segments"][0]["words"]) == 3


def test_export_writes_bom_srt_vtt_and_json(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    out_dir = tmp_path / "exports"
    res = client.post(
        "/export",
        json={
            "output_dir": str(out_dir),
            "base_name": "Ep12_am_v1",
            "language": "am",
            "engine": "local_whisper",
            "source_origin_sec": 12.5,
            "duration_sec": 2.0,
            "segments": [
                {"id": 1, "start": 0.4, "end": 1.9, "text": "ሰላም እንዴት ናችሁ።"},
            ],
            "strip_trailing_ethiopic_period": True,
        },
    )
    assert res.status_code == 200
    data = res.json()
    srt_bytes = Path(data["srt_path"]).read_bytes()
    assert srt_bytes.startswith(b"\xef\xbb\xbf")
    assert "ሰላም እንዴት ናችሁ" in srt_bytes.decode("utf-8-sig")
    assert Path(data["vtt_path"]).read_text(encoding="utf-8").startswith("WEBVTT\n")
    json_data = json.loads(Path(data["json_path"]).read_text(encoding="utf-8"))
    assert json_data["source_origin_sec"] == 12.5
    assert data["cue_count"] == 1


def test_port_and_pid_helpers() -> None:
    port = find_free_port(8765, 8780)
    assert 1 <= port <= 65535
    assert is_pid_alive(os.getpid()) is True
    assert is_pid_alive(-1) is False


def test_humanize_backend_error_messages() -> None:
    from app.main import humanize_backend_error

    assert "invalid" in humanize_backend_error(RuntimeError("400 API_KEY_INVALID")).lower()
    assert "busy" in humanize_backend_error(RuntimeError("503 UNAVAILABLE")).lower()
    assert "rate limit" in humanize_backend_error(RuntimeError("429 RESOURCE_EXHAUSTED")).lower()
    assert "downloaded" in humanize_backend_error(FileNotFoundError("model missing")).lower()


def test_job_cancel_endpoint(tmp_path: Path) -> None:
    import time

    class SlowTranscriber(BaseTranscriber):
        name = "local_whisper"
        supported_languages = ("am",)

        def transcribe(
            self,
            audio_path: Path,
            options: TranscriptionOptions,
            *,
            on_progress: ProgressCallback | None = None,
        ) -> list[CaptionSegment]:
            for _ in range(40):
                if options.is_cancelled and options.is_cancelled():
                    from app.engines import TranscriptionCancelledError

                    raise TranscriptionCancelledError("cancelled")
                time.sleep(0.05)
            return []

    app = create_app(
        data_dir=tmp_path / "appdata",
        extra_model_dirs=[],
        use_keyring=False,
        parent_pid=os.getpid(),
        engine_factory=lambda *args: SlowTranscriber(),
    )
    client = TestClient(app)
    wav = tmp_path / "slow.wav"
    sf.write(wav, np.zeros(16000, dtype=np.float32), 16000, subtype="PCM_16")

    started = client.post(
        "/transcribe",
        json={"external_audio_path": str(wav), "language": "am", "engine": "local_whisper"},
    )
    assert started.status_code == 200
    job_id = started.json()["job_id"]

    cancel = client.post(f"/jobs/{job_id}/cancel")
    assert cancel.status_code == 200
    assert cancel.json()["status"] == "cancelling"

    sse_res = client.get(f"/jobs/{job_id}/events")
    events = _parse_sse_events(sse_res.text)
    assert events[-1]["status"] == "cancelled"
