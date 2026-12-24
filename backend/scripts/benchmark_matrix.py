"""Benchmark matrix across all 3 languages (am/om/ti), short & long forms, GPU/CPU/Gemini."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.audio_builder import extract_external_audio  # noqa: E402
from app.engines import (  # noqa: E402
    GeminiTranscriber,
    LocalCtcTranscriber,
    LocalWhisperTranscriber,
    TranscriptionOptions,
)
from app.formatter import format_segments, write_json, write_srt, write_vtt  # noqa: E402
from app.schemas import TranscriptDocument  # noqa: E402

SAMPLES_DIR = REPO_ROOT / "samples"
DEFAULT_OUTPUT_DIR = SAMPLES_DIR / "benchmark_out"
WHISPER_DIR = REPO_ROOT / "models" / "phase0_spike" / "shook-medium-amharic-2k-ct2-fp16"
CTC_DIR = REPO_ROOT / "models" / "phase0_spike" / "hohe-asr-amharic-onnx"


@dataclass(frozen=True, slots=True)
class SampleItem:
    language: str
    form: str
    path: Path


SAMPLES: tuple[SampleItem, ...] = (
    SampleItem("am", "short", SAMPLES_DIR / "amharic_16k.wav"),
    SampleItem("om", "short", SAMPLES_DIR / "afan_oromoo_16k.wav"),
    SampleItem("ti", "short", SAMPLES_DIR / "tigrigna_16k.wav"),
    SampleItem("am", "long", SAMPLES_DIR / "amharic_long.MP3"),
    SampleItem("om", "long", SAMPLES_DIR / "afanoromoo_long.MP3"),
    SampleItem("ti", "long", SAMPLES_DIR / "tigray_long.MP3"),
)


def _parse_csv_arg(value: str, allowed: tuple[str, ...]) -> list[str]:
    if value.strip().lower() == "all":
        return list(allowed)
    picked = [item.strip().lower() for item in value.split(",") if item.strip()]
    invalid = [item for item in picked if item not in allowed]
    if invalid:
        raise ValueError(f"Invalid option(s) {invalid}; allowed: {allowed} or 'all'")
    return picked


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark EthioCaptions across modes & clips")
    parser.add_argument(
        "--modes",
        default="all",
        help="Comma-separated: gpu,cpu,gemini or 'all'",
    )
    parser.add_argument(
        "--forms",
        default="all",
        help="Comma-separated: short,long or 'all'",
    )
    parser.add_argument(
        "--languages",
        default="all",
        help="Comma-separated: am,om,ti or 'all'",
    )
    parser.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_DIR),
        help="Directory for generated .srt/.vtt/.json outputs and summary.json",
    )
    args = parser.parse_args()

    modes = _parse_csv_arg(args.modes, ("gpu", "cpu", "gemini"))
    forms = _parse_csv_arg(args.forms, ("short", "long"))
    languages = _parse_csv_arg(args.languages, ("am", "om", "ti"))
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    engines: dict[str, object] = {}

    if "gpu" in modes:
        if (WHISPER_DIR / "model.bin").exists():
            engines["gpu"] = LocalWhisperTranscriber(WHISPER_DIR, device="cuda")
        else:
            print(f"[SKIP gpu] Missing CT2 model dir: {WHISPER_DIR}")

    if "cpu" in modes:
        if (CTC_DIR / "model.onnx").exists():
            engines["cpu"] = LocalCtcTranscriber(CTC_DIR)
        else:
            print(f"[SKIP cpu] Missing ONNX model dir: {CTC_DIR}")

    if "gemini" in modes:
        if gemini_key:
            engines["gemini"] = GeminiTranscriber(api_key=gemini_key)
        else:
            print("[SKIP gemini] GEMINI_API_KEY not set in this shell.")

    selected = [
        item for item in SAMPLES if item.form in forms and item.language in languages
    ]
    summary: list[dict[str, object]] = []

    with tempfile.TemporaryDirectory(prefix="ethio_bench_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for item in selected:
            if not item.path.exists():
                print(f"[SKIP missing] {item.path}")
                continue

            t_ext = time.perf_counter()
            wav_path = tmp_root / f"{item.language}_{item.form}.wav"
            build_res = extract_external_audio(item.path, wav_path)
            extract_s = time.perf_counter() - t_ext
            print(
                f"\n=== {item.language.upper()} / {item.form} ({item.path.name}, "
                f"{build_res.duration_sec / 60:.2f} min, extract {extract_s:.2f}s) ==="
            )

            for mode in modes:
                engine = engines.get(mode)
                if engine is None:
                    continue
                if mode in ("gpu", "cpu") and item.language != "am":
                    print(f"  [{mode}] SKIP (local offline mode supports 'am' only)")
                    continue

                stem = f"{item.language}_{item.form}_{mode}"
                print(f"  [{mode}] running...")
                t0 = time.perf_counter()
                try:
                    raw_segs = engine.transcribe(  # type: ignore[attr-defined]
                        wav_path,
                        TranscriptionOptions(
                            language=item.language,  # type: ignore[arg-type]
                            keep_english_loanwords=True,
                            strip_trailing_ethiopic_period=True,
                        ),
                        on_progress=lambda msg, cur, tot: (
                            print(f"    ... {msg} ({cur}/{tot})", flush=True)
                            if cur == 1 or cur == tot or cur % 20 == 0
                            else None
                        ),
                    )
                    elapsed = time.perf_counter() - t0
                    formatted = format_segments(raw_segs, item.language)
                    rtf = elapsed / max(0.001, build_res.duration_sec)
                    word_count = sum(len(s.words) for s in formatted)

                    srt_path = write_srt(formatted, output_dir / f"{stem}.srt")
                    write_vtt(formatted, output_dir / f"{stem}.vtt")
                    write_json(
                        TranscriptDocument(
                            language=item.language,
                            engine=getattr(engine, "name", mode),
                            source_origin_sec=0.0,
                            duration_sec=build_res.duration_sec,
                            segments=formatted,
                        ),
                        output_dir / f"{stem}.json",
                    )

                    print(
                        f"  [{mode}] OK in {elapsed:.2f}s (RTF {rtf:.3f}x) | "
                        f"{len(formatted)} cues | {word_count} word timings -> {srt_path.name}"
                    )
                    for seg in formatted[:2]:
                        preview = " / ".join(seg.lines) if seg.lines else seg.text
                        print(f"    [{seg.start:.2f}s->{seg.end:.2f}s] {preview}")

                    summary.append(
                        {
                            "language": item.language,
                            "form": item.form,
                            "mode": mode,
                            "status": "ok",
                            "duration_sec": round(build_res.duration_sec, 2),
                            "elapsed_sec": round(elapsed, 2),
                            "rtf": round(rtf, 3),
                            "cues": len(formatted),
                            "words": word_count,
                            "srt": str(srt_path),
                        }
                    )
                except Exception as exc:
                    elapsed = time.perf_counter() - t0
                    print(f"  [{mode}] ERROR after {elapsed:.2f}s: {type(exc).__name__}: {exc}")
                    summary.append(
                        {
                            "language": item.language,
                            "form": item.form,
                            "mode": mode,
                            "status": "error",
                            "elapsed_sec": round(elapsed, 2),
                            "error": f"{type(exc).__name__}: {exc}",
                        }
                    )

    summary_path = output_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
        newline="\n",
    )
    print(f"\nSaved benchmark summary -> {summary_path}")


if __name__ == "__main__":
    main()
