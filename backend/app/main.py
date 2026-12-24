"""FastAPI server exposing EthioCaptions hardware, model, transcription, and export APIs."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import tempfile
import threading
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import __version__
from app.audio_builder import AudioBuildError, build_timeline_wav, extract_external_audio
from app.config import AppSettings, ConfigStore, ParentPidWatchdog, find_free_port
from app.engines import (
    BaseTranscriber,
    GeminiTranscriber,
    LocalCtcTranscriber,
    LocalWhisperTranscriber,
    TranscriptionCancelledError,
    TranscriptionOptions,
)
from app.formatter import format_segments, write_json, write_srt, write_vtt
from app.hardware import HardwareReport, detect_hardware
from app.model_manager import ModelInfo, ModelManager
from app.schemas import (
    CaptionSegment,
    LanguageCode,
    TimelineIssue,
    TranscribeRequest,
    TranscriptDocument,
)

EngineFactory = Callable[[str, str, ConfigStore, ModelManager], BaseTranscriber]


@dataclass
class TranscriptionJob:
    """In-memory state for a running transcription job streamed via SSE."""

    job_id: str
    status: Literal["queued", "running", "done", "error", "cancelled"] = "queued"
    stage: str = "queued"
    percent: int = 0
    message: str = "Queued"
    warnings: list[TimelineIssue] = field(default_factory=list)
    blockers: list[TimelineIssue] = field(default_factory=list)
    result: TranscriptDocument | None = None
    error: str | None = None
    error_detail: str | None = None
    cancel_requested: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def is_cancelled(self) -> bool:
        with self._lock:
            return self.cancel_requested

    def request_cancel(self) -> None:
        with self._lock:
            self.cancel_requested = True
            if self.status in ("queued", "running"):
                self.message = "Cancelling…"

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "job_id": self.job_id,
                "status": self.status,
                "stage": self.stage,
                "percent": self.percent,
                "message": self.message,
                "warnings": [w.model_dump() for w in self.warnings],
                "blockers": [b.model_dump() for b in self.blockers],
                "result": self.result.model_dump() if self.result else None,
                "error": self.error,
                "error_detail": self.error_detail,
            }

    def update(
        self,
        *,
        status: Literal["queued", "running", "done", "error", "cancelled"] | None = None,
        stage: str | None = None,
        percent: int | None = None,
        message: str | None = None,
        warnings: list[TimelineIssue] | None = None,
        blockers: list[TimelineIssue] | None = None,
        result: TranscriptDocument | None = None,
        error: str | None = None,
        error_detail: str | None = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self.status = status
            if stage is not None:
                self.stage = stage
            if percent is not None:
                self.percent = percent
            if message is not None:
                self.message = message
            if warnings is not None:
                self.warnings = warnings
            if blockers is not None:
                self.blockers = blockers
            if result is not None:
                self.result = result
            if error is not None:
                self.error = error
            if error_detail is not None:
                self.error_detail = error_detail


def humanize_backend_error(exc: Exception) -> str:
    """Convert raw SDK/runtime exceptions into clear, editor-friendly messages."""
    raw = str(exc)
    upper = raw.upper()
    if "API_KEY_INVALID" in upper or "API KEY NOT VALID" in upper:
        return "Your Gemini API key appears invalid. Open Settings (⚙) and update your key."
    if "GEMINI API KEY IS NOT CONFIGURED" in upper:
        return "No Gemini API key saved yet. Open Settings (⚙) to add your Google AI Studio key."
    if "503" in upper or "UNAVAILABLE" in upper:
        return "Gemini servers are temporarily busy. Wait a moment and try again."
    if "429" in upper or "RESOURCE_EXHAUSTED" in upper:
        return "Gemini rate limit reached. Wait a minute or try a shorter clip."
    if "404" in upper and "MODEL" in upper:
        return "The configured Gemini model was not found. Check Settings (⚙) or update the plugin."
    if isinstance(exc, FileNotFoundError) or "NOT INSTALLED YET" in upper:
        return "The selected local model is not downloaded yet. Open Settings (⚙) to download it."
    if "CUBLAS64" in upper or "CUDA" in upper:
        return "GPU acceleration could not initialize. Try switching or updating NVIDIA drivers."
    if "GETADDRINFO FAILED" in upper or "CONNECTERROR" in upper:
        return "Could not connect to the internet. Check your connection for Online Gemini mode."
    return raw or type(exc).__name__


class SettingsResponse(BaseModel):
    has_api_key: bool
    keep_english_loanwords: bool
    strip_trailing_ethiopic_period: bool
    default_ethiopic_cpl: int
    default_qubee_cpl: int
    gemini_model: str
    whisper_model_repo: str
    ctc_model_repo: str


class SettingsUpdateRequest(BaseModel):
    gemini_api_key: str | None = None
    clear_api_key: bool = False
    keep_english_loanwords: bool | None = None
    strip_trailing_ethiopic_period: bool | None = None
    default_ethiopic_cpl: int | None = Field(default=None, ge=20, le=60)
    default_qubee_cpl: int | None = Field(default=None, ge=24, le=70)
    gemini_model: str | None = None
    whisper_model_repo: str | None = None
    ctc_model_repo: str | None = None


class ModelDownloadRequest(BaseModel):
    engine_name: Literal["local_whisper", "local_ctc"]
    repo_id: str | None = None


class ExportRequest(BaseModel):
    output_dir: str
    base_name: str
    language: str
    engine: str
    source_origin_sec: float = Field(default=0.0, ge=0.0)
    duration_sec: float = Field(default=0.0, ge=0.0)
    segments: list[CaptionSegment]
    strip_trailing_ethiopic_period: bool = True
    cpl_override: int | None = Field(default=None, ge=16, le=80)
    write_vtt_file: bool = True


class ExportResponse(BaseModel):
    srt_path: str
    json_path: str
    vtt_path: str | None = None
    cue_count: int


def _settings_to_response(config: ConfigStore, settings: AppSettings) -> SettingsResponse:
    return SettingsResponse(
        has_api_key=config.has_gemini_api_key(),
        keep_english_loanwords=settings.keep_english_loanwords,
        strip_trailing_ethiopic_period=settings.strip_trailing_ethiopic_period,
        default_ethiopic_cpl=settings.default_ethiopic_cpl,
        default_qubee_cpl=settings.default_qubee_cpl,
        gemini_model=settings.gemini_model,
        whisper_model_repo=settings.whisper_model_repo,
        ctc_model_repo=settings.ctc_model_repo,
    )


def _resolve_engine_name(choice: str, language: LanguageCode, hardware: HardwareReport) -> str:
    if choice == "auto_local":
        resolved = hardware.recommended_local_engine
    else:
        resolved = choice
    if resolved in ("local_whisper", "local_ctc") and language != "am":
        raise HTTPException(
            status_code=400,
            detail=(
                f"Local offline mode only supports Amharic ('am'). "
                f"Switch to Online Gemini mode for '{language}'."
            ),
        )
    return resolved


def _default_engine_factory(
    engine_name: str,
    _language: str,
    config: ConfigStore,
    models: ModelManager,
) -> BaseTranscriber:
    settings = config.load_settings()
    if engine_name == "gemini":
        api_key = config.get_gemini_api_key()
        if not api_key:
            raise ValueError(
                "Gemini API key is not configured. Save your Google AI Studio key in Settings."
            )
        return GeminiTranscriber(api_key=api_key, model_name=settings.gemini_model)

    model_dir = models.resolve_model_dir(engine_name)
    if model_dir is None:
        raise FileNotFoundError(
            f"Local model '{engine_name}' is not installed yet. Download it in Settings."
        )
    if engine_name == "local_whisper":
        return LocalWhisperTranscriber(model_dir=model_dir)
    if engine_name == "local_ctc":
        return LocalCtcTranscriber(model_dir=model_dir)
    raise ValueError(f"Unsupported engine: {engine_name}")


def _sse_event(payload: dict[str, object]) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _repo_root_spike_dir() -> list[Path]:
    candidate = Path(__file__).resolve().parents[2] / "models" / "phase0_spike"
    return [candidate] if candidate.exists() else []


def create_app(
    *,
    data_dir: str | Path | None = None,
    extra_model_dirs: list[Path] | None = None,
    use_keyring: bool = True,
    parent_pid: int | None = None,
    engine_factory: EngineFactory | None = None,
) -> FastAPI:
    """Create a configured FastAPI instance (isolated for both runtime and tests)."""
    config = ConfigStore(data_dir=data_dir, use_keyring=use_keyring)
    search_dirs = (
        extra_model_dirs if extra_model_dirs is not None else _repo_root_spike_dir()
    )
    models = ModelManager(config.models_dir, extra_search_dirs=search_dirs)
    resolve_engine = engine_factory or _default_engine_factory

    app = FastAPI(title="EthioCaptions Backend", version=__version__)
    # CEP panels load from file:// (origin "null"); server binds strictly to 127.0.0.1.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    jobs: dict[str, TranscriptionJob] = {}
    jobs_lock = threading.Lock()
    app.state.config = config
    app.state.models = models
    app.state.parent_pid = parent_pid

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "version": __version__,
            "parent_pid": parent_pid,
        }

    @app.get("/hardware", response_model=HardwareReport)
    def hardware() -> HardwareReport:
        return detect_hardware()

    @app.get("/settings", response_model=SettingsResponse)
    def get_settings() -> SettingsResponse:
        return _settings_to_response(config, config.load_settings())

    @app.put("/settings", response_model=SettingsResponse)
    def update_settings(body: SettingsUpdateRequest) -> SettingsResponse:
        if body.clear_api_key:
            config.clear_gemini_api_key()
        elif body.gemini_api_key is not None:
            config.set_gemini_api_key(body.gemini_api_key)

        settings = config.load_settings()
        for field_name in (
            "keep_english_loanwords",
            "strip_trailing_ethiopic_period",
            "default_ethiopic_cpl",
            "default_qubee_cpl",
            "gemini_model",
            "whisper_model_repo",
            "ctc_model_repo",
        ):
            val = getattr(body, field_name)
            if val is not None:
                setattr(settings, field_name, val)

        saved = config.save_settings(settings)
        return _settings_to_response(config, saved)

    @app.get("/models", response_model=list[ModelInfo])
    def list_models() -> list[ModelInfo]:
        settings = config.load_settings()
        overrides = {
            "local_whisper": settings.whisper_model_repo,
            "local_ctc": settings.ctc_model_repo,
        }
        return models.list_models(repo_overrides=overrides)

    @app.post("/models/download")
    def start_model_download(body: ModelDownloadRequest) -> dict[str, object]:
        settings = config.load_settings()
        override = (
            body.repo_id
            or (
                settings.whisper_model_repo
                if body.engine_name == "local_whisper"
                else settings.ctc_model_repo
            )
            or None
        )
        job = models.start_download(body.engine_name, repo_id=override)
        return job.snapshot()

    @app.get("/models/download/{job_id}/events")
    async def model_download_events(job_id: str) -> StreamingResponse:
        job = models.get_job(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Download job not found")

        async def _stream() -> AsyncIterator[str]:
            last_sent: str | None = None
            while True:
                snap = job.snapshot()
                encoded = _sse_event(snap)
                if encoded != last_sent:
                    yield encoded
                    last_sent = encoded
                if snap["status"] in ("done", "error"):
                    return
                await asyncio.sleep(0.25)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    def _run_transcription_job(
        job: TranscriptionJob,
        req: TranscribeRequest,
        engine_name: str,
    ) -> None:
        temp_wav: Path | None = None
        try:
            job.update(
                status="running",
                stage="validating_audio",
                percent=5,
                message="Validating and extracting audio...",
            )
            with tempfile.TemporaryDirectory(prefix="ethio_job_", dir=config.temp_dir) as tmp_dir:
                temp_wav = Path(tmp_dir) / "timeline_16k.wav"
                if req.timeline_manifest is not None:
                    build_res = build_timeline_wav(req.timeline_manifest, temp_wav)
                else:
                    build_res = extract_external_audio(req.external_audio_path or "", temp_wav)

                job.update(
                    stage="transcribing",
                    percent=20,
                    message=f"Starting {engine_name}...",
                    warnings=build_res.warnings,
                )
                transcriber = resolve_engine(engine_name, req.language, config, models)

                def _on_progress(msg: str, cur: int, tot: int) -> None:
                    pct = 20 + int((cur / max(1, tot)) * 65)
                    job.update(stage="transcribing", percent=min(85, pct), message=msg)

                raw_segments = transcriber.transcribe(
                    temp_wav,
                    TranscriptionOptions(
                        language=req.language,
                        keep_english_loanwords=req.keep_english_loanwords,
                        strip_trailing_ethiopic_period=req.strip_trailing_ethiopic_period,
                        sample_rate=build_res.sample_rate,
                        is_cancelled=job.is_cancelled,
                    ),
                    on_progress=_on_progress,
                )
                if job.is_cancelled():
                    raise TranscriptionCancelledError("Transcription cancelled by user.")

                job.update(stage="formatting", percent=92, message="Formatting captions...")
                detected_lang = getattr(transcriber, "last_detected_language", None)
                out_lang = (
                    detected_lang
                    if req.language == "auto" and detected_lang in ("am", "ti", "om")
                    else req.language
                )
                formatted = format_segments(
                    raw_segments,
                    language=out_lang,
                    strip_trailing_ethiopic_period=req.strip_trailing_ethiopic_period,
                    cpl_override=req.cpl_override,
                )
                doc = TranscriptDocument(
                    language=out_lang,
                    engine=engine_name,
                    source_origin_sec=build_res.source_origin_sec,
                    duration_sec=build_res.duration_sec,
                    segments=formatted,
                )
                job.update(
                    status="done",
                    stage="done",
                    percent=100,
                    message=f"Done ({len(formatted)} captions)",
                    result=doc,
                )
        except TranscriptionCancelledError:
            job.update(
                status="cancelled",
                stage="cancelled",
                percent=0,
                message="Transcription cancelled.",
            )
        except AudioBuildError as exc:
            job.update(
                status="error",
                stage="blocked",
                percent=100,
                message=str(exc),
                blockers=exc.blockers,
                error=str(exc),
                error_detail=str(exc),
            )
        except Exception as exc:
            friendly = humanize_backend_error(exc)
            job.update(
                status="error",
                stage="error",
                percent=100,
                message=friendly,
                error=friendly,
                error_detail=f"{type(exc).__name__}: {exc}",
            )

    @app.post("/transcribe")
    def start_transcription(req: TranscribeRequest) -> dict[str, object]:
        if req.timeline_manifest is not None and (
            req.timeline_manifest.status == "blocked" or req.timeline_manifest.blockers
        ):
            raise HTTPException(
                status_code=400,
                detail={
                    "message": "Timeline preflight blocked transcription.",
                    "blockers": [b.model_dump() for b in req.timeline_manifest.blockers],
                },
            )

        hw = detect_hardware()
        engine_name = _resolve_engine_name(req.engine, req.language, hw)

        job = TranscriptionJob(job_id=uuid.uuid4().hex)
        with jobs_lock:
            jobs[job.job_id] = job

        thread = threading.Thread(
            target=_run_transcription_job,
            args=(job, req, engine_name),
            daemon=True,
            name=f"transcribe-{job.job_id[:8]}",
        )
        thread.start()
        return {"job_id": job.job_id, "engine": engine_name, "status": "queued"}

    @app.post("/jobs/{job_id}/cancel")
    def cancel_job(job_id: str) -> dict[str, object]:
        with jobs_lock:
            job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Transcription job not found")
        job.request_cancel()
        return {"job_id": job_id, "status": "cancelling"}

    @app.get("/jobs/{job_id}/events")
    async def job_events(job_id: str) -> StreamingResponse:
        with jobs_lock:
            job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Transcription job not found")

        async def _stream() -> AsyncIterator[str]:
            last_sent: str | None = None
            while True:
                snap = job.snapshot()
                encoded = _sse_event(snap)
                if encoded != last_sent:
                    yield encoded
                    last_sent = encoded
                if snap["status"] in ("done", "error", "cancelled"):
                    return
                await asyncio.sleep(0.15)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    @app.post("/export", response_model=ExportResponse)
    def export_captions(body: ExportRequest) -> ExportResponse:
        out_dir = Path(body.output_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_base = "".join(
            ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in body.base_name
        )
        safe_base = safe_base.strip("._") or "ethiocaptions"

        formatted = format_segments(
            body.segments,
            language=body.language,
            strip_trailing_ethiopic_period=body.strip_trailing_ethiopic_period,
            cpl_override=body.cpl_override,
        )
        srt_path = write_srt(formatted, out_dir / f"{safe_base}.srt")
        doc = TranscriptDocument(
            language=body.language,
            engine=body.engine,
            source_origin_sec=body.source_origin_sec,
            duration_sec=body.duration_sec,
            segments=formatted,
        )
        json_path = write_json(doc, out_dir / f"{safe_base}.json")
        vtt_path = (
            str(write_vtt(formatted, out_dir / f"{safe_base}.vtt"))
            if body.write_vtt_file
            else None
        )
        return ExportResponse(
            srt_path=str(srt_path),
            json_path=str(json_path),
            vtt_path=vtt_path,
            cue_count=len(formatted),
        )

    return app


app = create_app()


def main() -> None:
    parser = argparse.ArgumentParser(description="EthioCaptions local FastAPI backend")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="0 auto-picks 8765-8780")
    parser.add_argument("--parent-pid", type=int, default=0)
    args = parser.parse_args()

    port = args.port or find_free_port(host=args.host)
    server_app = create_app(parent_pid=args.parent_pid or None)

    watchdog: ParentPidWatchdog | None = None
    if args.parent_pid > 0:
        watchdog = ParentPidWatchdog(
            args.parent_pid,
            on_parent_exit=lambda: os.kill(os.getpid(), signal.SIGTERM),
        )
        watchdog.start()

    print(f"ETHIO_CAPTIONS_READY port={port}", flush=True)
    import uvicorn

    try:
        uvicorn.run(server_app, host=args.host, port=port, log_level="warning")
    finally:
        if watchdog is not None:
            watchdog.stop()


if __name__ == "__main__":
    main()
