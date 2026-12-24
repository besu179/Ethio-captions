"""Local GPU/CPU Amharic engine using CTranslate2 (faster-whisper) + Silero VAD."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

import soundfile as sf

from app.engines.base import (
    BaseTranscriber,
    ProgressCallback,
    TranscriptionCancelledError,
    TranscriptionOptions,
)
from app.schemas import CaptionSegment, WordTiming
from app.vad import AudioChunk, detect_speech_segments, stitch_chunk_segments


def register_cuda_dlls() -> None:
    """Add bundled NVIDIA/CUDA DLL directories to PATH on Windows when present."""
    if sys.platform != "win32":
        return
    site_packages = Path(sys.executable).resolve().parent.parent / "Lib" / "site-packages"
    for rel in ("torch/lib", "nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_runtime/bin"):
        dll_dir = site_packages / rel
        if dll_dir.exists():
            os.add_dll_directory(str(dll_dir))
            os.environ["PATH"] = f"{dll_dir}{os.pathsep}{os.environ.get('PATH', '')}"


class LocalWhisperTranscriber(BaseTranscriber):
    """Runs CTranslate2-converted b1n1yam/shook-medium-amharic-2k with word timestamps."""

    name = "local_whisper"
    supported_languages = ("am",)

    def __init__(
        self,
        model_dir: str | Path,
        *,
        device: str = "auto",
        compute_type: str | None = None,
        beam_size: int = 5,
        model_instance: Any | None = None,
    ) -> None:
        self.model_dir = Path(model_dir)
        self.device = device
        self.compute_type = compute_type
        self.beam_size = beam_size
        self._model = model_instance

    def _resolve_device(self) -> tuple[str, str]:
        if self.device != "auto":
            ct = self.compute_type or ("float16" if self.device == "cuda" else "int8")
            return self.device, ct

        register_cuda_dlls()
        import ctranslate2

        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda", self.compute_type or "float16"
        return "cpu", self.compute_type or "int8"

    def _get_model(self) -> Any:
        if self._model is not None:
            return self._model
        if not (self.model_dir / "model.bin").exists():
            raise FileNotFoundError(
                f"CTranslate2 Whisper model not found at {self.model_dir}. "
                "Download it from the Model Manager first."
            )
        register_cuda_dlls()
        device, compute_type = self._resolve_device()
        from faster_whisper import WhisperModel

        self._model = WhisperModel(str(self.model_dir), device=device, compute_type=compute_type)
        return self._model

    def transcribe(
        self,
        audio_path: Path,
        options: TranscriptionOptions,
        *,
        on_progress: ProgressCallback | None = None,
        chunks: list[AudioChunk] | None = None,
    ) -> list[CaptionSegment]:
        self._check_language(options.language)
        audio, sr = sf.read(audio_path, dtype="float32")
        if sr != options.sample_rate:
            raise ValueError(f"Expected {options.sample_rate}Hz audio, got {sr}Hz")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)

        speech_chunks = (
            chunks
            if chunks is not None
            else detect_speech_segments(
                audio,
                sample_rate=options.sample_rate,
                max_speech_duration_s=15.0,
            )
        )
        if not speech_chunks:
            return []

        model = self._get_model()
        total = len(speech_chunks)
        chunk_results: list[tuple[AudioChunk, list[CaptionSegment]]] = []

        for idx, ch in enumerate(speech_chunks, start=1):
            if options.is_cancelled and options.is_cancelled():
                raise TranscriptionCancelledError("Transcription cancelled by user.")
            if on_progress:
                on_progress(f"transcribing {idx}/{total}", idx, total)

            s_idx = int(ch.start * options.sample_rate)
            e_idx = int(ch.end * options.sample_rate)
            slice_audio = audio[s_idx:e_idx]
            if len(slice_audio) == 0:
                continue

            raw_segs, _ = model.transcribe(
                slice_audio,
                language="am",
                task="transcribe",
                beam_size=self.beam_size,
                word_timestamps=True,
                vad_filter=False,
            )

            local_segs: list[CaptionSegment] = []
            for seg in raw_segs:
                text = (seg.text or "").strip()
                if not text:
                    continue
                words: list[WordTiming] = []
                for w in getattr(seg, "words", None) or []:
                    w_text = (w.word or "").strip()
                    if not w_text:
                        continue
                    w_start = max(0.0, round(float(w.start), 3))
                    w_end = max(w_start, round(float(w.end), 3))
                    words.append(WordTiming(word=w_text, start=w_start, end=w_end))

                s_start = max(0.0, round(float(seg.start), 3))
                s_end = max(s_start, round(float(seg.end), 3))
                local_segs.append(
                    CaptionSegment(
                        id=len(local_segs) + 1,
                        start=s_start,
                        end=s_end,
                        text=text,
                        words=words,
                    )
                )

            chunk_results.append((ch, local_segs))

        return stitch_chunk_segments(chunk_results)
