"""PyTorch-free local CPU Amharic engine using ONNX Runtime (snapwre/hohe-asr-amharic)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

from app.engines.base import (
    BaseTranscriber,
    ProgressCallback,
    TranscriptionCancelledError,
    TranscriptionOptions,
)
from app.schemas import CaptionSegment
from app.vad import AudioChunk, detect_speech_segments, stitch_chunk_segments


class LocalCtcTranscriber(BaseTranscriber):
    """Runs ONNX-exported snapwre/hohe-asr-amharic CTC model on CPU with Silero VAD chunks."""

    name = "local_ctc"
    supported_languages = ("am",)

    def __init__(
        self,
        model_dir: str | Path,
        *,
        session: Any | None = None,
        processor: Any | None = None,
    ) -> None:
        self.model_dir = Path(model_dir)
        self._session = session
        self._processor = processor

    def _get_session_and_processor(self) -> tuple[Any, Any]:
        if self._session is not None and self._processor is not None:
            return self._session, self._processor

        onnx_path = self.model_dir / "model.onnx"
        if not onnx_path.exists():
            raise FileNotFoundError(
                f"ONNX CTC model not found at {onnx_path}. "
                "Download it from the Model Manager first."
            )

        if self._processor is None:
            from transformers import AutoProcessor

            self._processor = AutoProcessor.from_pretrained(str(self.model_dir))
        if self._session is None:
            import onnxruntime as ort

            opts = ort.SessionOptions()
            self._session = ort.InferenceSession(
                str(onnx_path),
                sess_options=opts,
                providers=["CPUExecutionProvider"],
            )
        return self._session, self._processor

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

        session, processor = self._get_session_and_processor()
        input_names = {inp.name for inp in session.get_inputs()}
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

            inputs = processor(
                slice_audio,
                sampling_rate=options.sample_rate,
                return_tensors="np",
            )
            ort_inputs = {k: np.asarray(v) for k, v in inputs.items() if k in input_names}
            logits = session.run(["logits"], ort_inputs)[0]
            pred_ids = np.argmax(logits, axis=-1)
            decoded = processor.batch_decode(pred_ids)[0].strip()

            if decoded:
                seg = CaptionSegment(
                    id=1,
                    start=0.0,
                    end=round(ch.duration, 3),
                    text=decoded,
                )
                chunk_results.append((ch, [seg]))

        return stitch_chunk_segments(chunk_results)
