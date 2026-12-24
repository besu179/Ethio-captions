"""On-demand local model registry and resumable Hugging Face downloader."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

ModelStatus = Literal["not_installed", "downloading", "ready"]


@dataclass(frozen=True, slots=True)
class ModelSpec:
    """Metadata for a downloadable local Amharic ASR model."""

    engine_name: str
    display_name: str
    folder_name: str
    marker_file: str
    default_repo_id: str
    approx_size_mb: int
    languages: tuple[str, ...]
    recommended_hardware: str
    attribution: str


MODEL_CATALOG: dict[str, ModelSpec] = {
    "local_whisper": ModelSpec(
        engine_name="local_whisper",
        display_name="Shook Medium Amharic (CTranslate2 FP16)",
        folder_name="shook-medium-amharic-2k-ct2-fp16",
        marker_file="model.bin",
        default_repo_id="b1n1yam/shook-medium-amharic-2k",
        approx_size_mb=1464,
        languages=("am",),
        recommended_hardware="NVIDIA GPU (>= 6 GB VRAM)",
        attribution="Derived from b1n1yam/shook-medium-amharic-2k (Whisper Medium)",
    ),
    "local_ctc": ModelSpec(
        engine_name="local_ctc",
        display_name="Hohe Amharic CTC (ONNX)",
        folder_name="hohe-asr-amharic-onnx",
        marker_file="model.onnx",
        default_repo_id="snapwre/hohe-asr-amharic",
        approx_size_mb=2313,
        languages=("am",),
        recommended_hardware="CPU / low VRAM",
        attribution="Derived from snapwre/hohe-asr-amharic (CC-BY-4.0)",
    ),
}


class ModelInfo(BaseModel):
    """API response item for GET /models."""

    engine_name: str
    display_name: str
    status: ModelStatus
    repo_id: str
    model_dir: str
    approx_size_mb: int
    languages: list[str]
    recommended_hardware: str
    attribution: str


@dataclass
class DownloadJob:
    """Tracks a background model download streamed over SSE."""

    job_id: str
    engine_name: str
    status: Literal["queued", "downloading", "done", "error"] = "queued"
    percent: int = 0
    message: str = "Queued"
    error: str | None = None
    target_dir: str = ""
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            return {
                "job_id": self.job_id,
                "engine_name": self.engine_name,
                "status": self.status,
                "percent": self.percent,
                "message": self.message,
                "error": self.error,
                "target_dir": self.target_dir,
            }

    def update(
        self,
        *,
        status: Literal["queued", "downloading", "done", "error"] | None = None,
        percent: int | None = None,
        message: str | None = None,
        error: str | None = None,
    ) -> None:
        with self._lock:
            if status is not None:
                self.status = status
            if percent is not None:
                self.percent = percent
            if message is not None:
                self.message = message
            if error is not None:
                self.error = error


class ModelManager:
    """Resolves installed model paths and manages Hugging Face downloads."""

    def __init__(
        self,
        models_dir: Path,
        *,
        extra_search_dirs: list[Path] | None = None,
    ) -> None:
        self.models_dir = models_dir
        self.models_dir.mkdir(parents=True, exist_ok=True)
        self.extra_search_dirs = extra_search_dirs or []
        self._jobs: dict[str, DownloadJob] = {}
        self._active_by_engine: dict[str, str] = {}
        self._lock = threading.Lock()

    def resolve_model_dir(self, engine_name: str) -> Path | None:
        spec = MODEL_CATALOG.get(engine_name)
        if spec is None:
            return None
        candidates = [self.models_dir / spec.folder_name]
        candidates.extend(base / spec.folder_name for base in self.extra_search_dirs)
        for cand in candidates:
            if (cand / spec.marker_file).exists():
                return cand
        return None

    def list_models(self, repo_overrides: dict[str, str] | None = None) -> list[ModelInfo]:
        overrides = repo_overrides or {}
        items: list[ModelInfo] = []
        for engine_name, spec in MODEL_CATALOG.items():
            resolved = self.resolve_model_dir(engine_name)
            with self._lock:
                active_id = self._active_by_engine.get(engine_name)
                active_job = self._jobs.get(active_id) if active_id else None
                is_downloading = active_job is not None and active_job.status in (
                    "queued",
                    "downloading",
                )
            if resolved is not None:
                status: ModelStatus = "ready"
                model_dir = str(resolved)
            elif is_downloading:
                status = "downloading"
                model_dir = str(self.models_dir / spec.folder_name)
            else:
                status = "not_installed"
                model_dir = str(self.models_dir / spec.folder_name)

            items.append(
                ModelInfo(
                    engine_name=spec.engine_name,
                    display_name=spec.display_name,
                    status=status,
                    repo_id=overrides.get(engine_name) or spec.default_repo_id,
                    model_dir=model_dir,
                    approx_size_mb=spec.approx_size_mb,
                    languages=list(spec.languages),
                    recommended_hardware=spec.recommended_hardware,
                    attribution=spec.attribution,
                )
            )
        return items

    def get_job(self, job_id: str) -> DownloadJob | None:
        with self._lock:
            return self._jobs.get(job_id)

    def start_download(
        self,
        engine_name: str,
        *,
        repo_id: str | None = None,
    ) -> DownloadJob:
        spec = MODEL_CATALOG.get(engine_name)
        if spec is None:
            raise ValueError(f"Unknown local model engine: {engine_name}")

        target_dir = self.models_dir / spec.folder_name
        resolved_repo = (repo_id or spec.default_repo_id).strip()
        job = DownloadJob(
            job_id=uuid.uuid4().hex,
            engine_name=engine_name,
            status="queued",
            percent=0,
            message=f"Starting download from {resolved_repo}",
            target_dir=str(target_dir),
        )
        with self._lock:
            self._jobs[job.job_id] = job
            self._active_by_engine[engine_name] = job.job_id

        thread = threading.Thread(
            target=self._run_download,
            args=(job, resolved_repo, target_dir),
            daemon=True,
            name=f"download-{engine_name}",
        )
        thread.start()
        return job

    def _run_download(self, job: DownloadJob, repo_id: str, target_dir: Path) -> None:
        stop_poll = threading.Event()
        spec = MODEL_CATALOG.get(job.engine_name)
        expected_bytes = max(1, (spec.approx_size_mb if spec else 1500) * 1024 * 1024)

        def _dir_bytes() -> int:
            total = 0
            if not target_dir.exists():
                return 0
            for root, _dirs, files in os.walk(target_dir):
                for fname in files:
                    try:
                        total += (Path(root) / fname).stat().st_size
                    except OSError:
                        pass
            return total

        def _poll_progress() -> None:
            while not stop_poll.wait(0.5):
                downloaded = _dir_bytes()
                mb = downloaded / (1024 * 1024)
                est_mb = expected_bytes / (1024 * 1024)
                pct = min(95, max(2, int((downloaded / expected_bytes) * 100)))
                job.update(
                    status="downloading",
                    percent=pct,
                    message=f"Downloading… {mb:.0f} / ~{est_mb:.0f} MB ({pct}%)",
                )

        import os

        poller = threading.Thread(target=_poll_progress, daemon=True, name="dl-progress")
        try:
            from huggingface_hub import snapshot_download

            job.update(status="downloading", percent=2, message=f"Connecting to {repo_id}…")
            target_dir.mkdir(parents=True, exist_ok=True)
            poller.start()
            snapshot_download(repo_id=repo_id, local_dir=str(target_dir))
            stop_poll.set()
            job.update(status="done", percent=100, message="Download complete")
        except Exception as exc:
            stop_poll.set()
            job.update(status="error", message="Download failed", error=str(exc))
        finally:
            stop_poll.set()
            with self._lock:
                if self._active_by_engine.get(job.engine_name) == job.job_id:
                    self._active_by_engine.pop(job.engine_name, None)
