"""Online BYOK transcription engine using Google GenAI (gemini-3.5-flash-lite)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any, Literal

import soundfile as sf
from pydantic import BaseModel, Field

from app.engines.base import BaseTranscriber, ProgressCallback, TranscriptionOptions
from app.schemas import CaptionSegment
from app.vad import AudioChunk, plan_online_chunks, stitch_chunk_segments

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


class _GeminiSegment(BaseModel):
    start_sec: float = Field(ge=0.0)
    end_sec: float = Field(ge=0.0)
    text: str


class _GeminiTranscriptResponse(BaseModel):
    detected_language: Literal["am", "ti", "om", "mixed"] = "am"
    segments: list[_GeminiSegment] = Field(default_factory=list)


def build_gemini_prompt(language: str, keep_english_loanwords: bool) -> str:
    """Construct language- and orthography-specific transcription instructions."""
    if language == "am":
        lang_rule = (
            "Transcribe strictly in Amharic using Unicode Ge'ez (Fidäl) script (ሀ–ፖ). "
            "Use Ethiopic punctuation (፣, ።, ፤) where natural."
        )
    elif language == "ti":
        lang_rule = (
            "Transcribe strictly in Tigrinya using Unicode Ge'ez (Fidäl) script. "
            "Preserve Tigrinya-specific characters (ቐ/ቘ, ኸ, ቨ) and Tigrinya vocabulary; "
            "do not drift into Amharic spellings."
        )
    elif language == "om":
        lang_rule = (
            "Transcribe strictly in Afaan Oromoo using standard Qubee Latin orthography. "
            "Preserve long vowels (aa, ee, ii, oo, uu), geminated consonants (bb, dd, tt), "
            "digraphs (ch, dh, ny, ph, sh), and glottal stops (')."
        )
    else:
        lang_rule = (
            "Detect the spoken language (Amharic, Tigrinya, or Afaan Oromoo) and transcribe "
            "in its native script (Unicode Ge'ez/Fidäl for Amharic/Tigrinya; standard Qubee "
            "Latin orthography for Afaan Oromoo)."
        )

    if keep_english_loanwords:
        loanword_rule = (
            "Keep clearly spoken English technical terms, acronyms, and brand names "
            "(e.g., 'Adobe Premiere', 'AI', 'podcast', 'YouTube') in Latin script."
        )
    else:
        loanword_rule = (
            "Transliterate borrowed words naturally into the target script where standard."
        )

    return (
        "Transcribe the provided audio accurately into short, natural subtitle segments. "
        "Timestamps (start_sec, end_sec) must be relative to the beginning of this audio clip "
        "starting at 0.0 seconds. Do not skip spoken phrases and do not translate.\n"
        f"- {lang_rule}\n"
        f"- {loanword_rule}\n"
        "Return only valid JSON matching the requested schema."
    )


class GeminiTranscriber(BaseTranscriber):
    """Chunked online transcription engine using Google AI Studio BYOK."""

    name = "gemini"
    supported_languages = ("am", "ti", "om", "auto")

    def __init__(
        self,
        api_key: str | None = None,
        *,
        model_name: str | None = None,
        client: Any | None = None,
        target_chunk_s: float = 420.0,
        max_single_chunk_s: float = 480.0,
        overlap_s: float = 10.0,
    ) -> None:
        self.api_key = (api_key or os.environ.get("GEMINI_API_KEY") or "").strip()
        self.model_name = (
            model_name or os.environ.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL
        ).strip()
        self._client = client
        self.target_chunk_s = target_chunk_s
        self.max_single_chunk_s = max_single_chunk_s
        self.overlap_s = overlap_s
        self.last_detected_language: str | None = None

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.api_key:
            raise ValueError(
                "Gemini API key is not configured. Add your Google AI Studio key in Settings."
            )
        from google import genai

        self._client = genai.Client(api_key=self.api_key)
        return self._client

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

        planned = (
            chunks
            if chunks is not None
            else plan_online_chunks(
                audio,
                target_chunk_s=self.target_chunk_s,
                max_single_chunk_s=self.max_single_chunk_s,
                overlap_s=self.overlap_s,
                sample_rate=options.sample_rate,
            )
        )
        if not planned:
            return []

        from google.genai import types

        client = self._get_client()
        prompt = build_gemini_prompt(options.language, options.keep_english_loanwords)
        total = len(planned)
        chunk_results: list[tuple[AudioChunk, list[CaptionSegment]]] = []

        with tempfile.TemporaryDirectory(prefix="ethio_gemini_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            for idx, ch in enumerate(planned, start=1):
                if on_progress:
                    on_progress(f"transcribing chunk {idx}/{total}", idx, total)

                s_idx = int(ch.start * options.sample_rate)
                e_idx = int(ch.end * options.sample_rate)
                chunk_wav = tmp_root / f"chunk_{idx}.wav"
                sf.write(chunk_wav, audio[s_idx:e_idx], options.sample_rate, subtype="PCM_16")

                uploaded = client.files.upload(file=str(chunk_wav))
                try:
                    response = client.models.generate_content(
                        model=self.model_name,
                        contents=[uploaded, prompt],
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=_GeminiTranscriptResponse,
                            temperature=0.1,
                        ),
                    )
                    parsed = response.parsed
                    if isinstance(parsed, _GeminiTranscriptResponse):
                        payload = parsed
                    else:
                        payload = _GeminiTranscriptResponse.model_validate_json(response.text)

                    if self.last_detected_language is None:
                        self.last_detected_language = payload.detected_language

                    local_segs: list[CaptionSegment] = []
                    for raw_seg in payload.segments:
                        text = raw_seg.text.strip()
                        if not text:
                            continue
                        start_s = max(0.0, round(float(raw_seg.start_sec), 3))
                        end_s = max(start_s, round(float(raw_seg.end_sec), 3))
                        local_segs.append(
                            CaptionSegment(
                                id=len(local_segs) + 1,
                                start=start_s,
                                end=end_s,
                                text=text,
                            )
                        )
                    chunk_results.append((ch, local_segs))
                finally:
                    try:
                        client.files.delete(name=uploaded.name)
                    except Exception:
                        # Best-effort remote cleanup; never mask the primary transcription result.
                        pass

        return stitch_chunk_segments(chunk_results)
