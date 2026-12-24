"""Phase 0 feasibility spike: Silero VAD, Whisper CT2, Hohe CTC ONNX export, and optional Gemini."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLES_DIR = REPO_ROOT / "samples"
MODELS_DIR = REPO_ROOT / "models" / "phase0_spike"
AMHARIC_WAV = SAMPLES_DIR / "amharic_16k.wav"
OROMO_WAV = SAMPLES_DIR / "afan_oromoo_16k.wav"
TIGRINYA_WAV = SAMPLES_DIR / "tigrigna_16k.wav"


def register_cuda_dlls() -> None:
    """Ensure PyTorch/NVIDIA CUDA DLL folders inside venv are visible to CTranslate2 on Windows."""
    if sys.platform != "win32":
        return
    site_packages = Path(sys.executable).resolve().parent.parent / "Lib" / "site-packages"
    for rel in ("torch/lib", "nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_runtime/bin"):
        dll_dir = site_packages / rel
        if dll_dir.exists():
            os.add_dll_directory(str(dll_dir))
            os.environ["PATH"] = f"{dll_dir}{os.pathsep}{os.environ.get('PATH', '')}"


def check_environment() -> dict[str, object]:
    """Inspect Python, ONNX Runtime, CTranslate2, and PyTorch CUDA environment."""
    register_cuda_dlls()
    import ctranslate2
    import onnxruntime as ort
    import torch

    cuda_ok = torch.cuda.is_available()
    ct2_cuda = ctranslate2.get_cuda_device_count()
    info = {
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "torch_cuda_available": cuda_ok,
        "gpu_name": torch.cuda.get_device_name(0) if cuda_ok else None,
        "gpu_vram_mb": (
            round(torch.cuda.get_device_properties(0).total_memory / (1024 * 1024))
            if cuda_ok
            else 0
        ),
        "ctranslate2": ctranslate2.__version__,
        "ct2_cuda_devices": ct2_cuda,
        "ort_providers": ort.get_available_providers(),
    }
    print("\n=== 1. Environment Check ===")
    for k, v in info.items():
        print(f"  {k}: {v}")
    return info


def run_silero_vad_spike(wav_path: Path) -> list[dict[str, float]]:
    """Run Silero VAD ONNX (bundled with faster-whisper, zero PyTorch) on a 16kHz WAV."""
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    t0 = time.perf_counter()
    audio, sr = sf.read(wav_path, dtype="float32")
    assert sr == 16000, f"Expected 16kHz, got {sr}"
    if audio.ndim > 1:
        audio = audio.mean(axis=1)

    opts = VadOptions(
        threshold=0.45,
        min_speech_duration_ms=250,
        min_silence_duration_ms=350,
        speech_pad_ms=150,
        max_speech_duration_s=15.0,
    )
    timestamps = get_speech_timestamps(audio, vad_options=opts, sampling_rate=16000)
    elapsed = time.perf_counter() - t0

    chunks = [
        {"start": round(ts["start"] / 16000.0, 3), "end": round(ts["end"] / 16000.0, 3)}
        for ts in timestamps
    ]
    print("\n=== 2. Silero VAD ONNX Spike ===")
    print(f"  Audio duration: {len(audio) / 16000.0:.2f}s | VAD time: {elapsed:.3f}s")
    print(f"  Speech chunks detected: {len(chunks)}")
    for idx, ch in enumerate(chunks[:6], start=1):
        dur = ch["end"] - ch["start"]
        print(f"    chunk {idx}: {ch['start']:.2f}s -> {ch['end']:.2f}s ({dur:.2f}s)")
    if len(chunks) > 6:
        print(f"    ... ({len(chunks) - 6} more)")
    return chunks


def run_whisper_ct2_spike(wav_path: Path, chunks: list[dict[str, float]], use_cuda: bool) -> None:
    """Convert b1n1yam/shook-medium-amharic-2k to CTranslate2 and benchmark faster-whisper."""
    import ctranslate2
    from faster_whisper import WhisperModel
    from huggingface_hub import list_repo_files
    from transformers import AutoProcessor

    model_id = "b1n1yam/shook-medium-amharic-2k"
    ct2_dir = MODELS_DIR / "shook-medium-amharic-2k-ct2-fp16"
    ct2_dir.parent.mkdir(parents=True, exist_ok=True)

    print("\n=== 3. Whisper Amharic -> CTranslate2 + faster-whisper Spike ===")
    if not (ct2_dir / "model.bin").exists():
        print(f"  Inspecting Hugging Face files in {model_id}...")
        repo_files = set(list_repo_files(model_id))
        wanted_copy = [
            f
            for f in (
                "tokenizer.json",
                "tokenizer_config.json",
                "preprocessor_config.json",
                "generation_config.json",
                "vocab.json",
                "merges.txt",
                "normalizer.json",
                "added_tokens.json",
                "special_tokens_map.json",
            )
            if f in repo_files
        ]
        print(f"  Converting {model_id} -> {ct2_dir} (float16, copying {wanted_copy})...")
        t_conv = time.perf_counter()
        converter = ctranslate2.converters.TransformersConverter(
            model_id,
            copy_files=wanted_copy,
            load_as_float16=True,
        )
        converter.convert(str(ct2_dir), quantization="float16", force=True)
        if "tokenizer.json" not in repo_files:
            AutoProcessor.from_pretrained(model_id).save_pretrained(str(ct2_dir))
        print(f"  Conversion succeeded in {time.perf_counter() - t_conv:.1f}s")
    else:
        print(f"  Reusing existing CT2 directory: {ct2_dir}")

    device = "cuda" if use_cuda else "cpu"
    compute_type = "float16" if use_cuda else "int8"
    t_load = time.perf_counter()
    model = WhisperModel(str(ct2_dir), device=device, compute_type=compute_type)
    print(f"  Model loaded ({device}/{compute_type}) in {time.perf_counter() - t_load:.2f}s")

    audio, _ = sf.read(wav_path, dtype="float32")
    t_inf = time.perf_counter()
    segments_out = []
    word_count = 0
    for ch in chunks:
        s_idx = int(ch["start"] * 16000)
        e_idx = int(ch["end"] * 16000)
        seg_audio = audio[s_idx:e_idx]
        segs, _ = model.transcribe(
            seg_audio,
            language="am",
            task="transcribe",
            beam_size=5,
            word_timestamps=True,
            vad_filter=False,
        )
        for s in segs:
            text = s.text.strip()
            if not text:
                continue
            words = getattr(s, "words", None) or []
            word_count += len(words)
            segments_out.append(
                {
                    "start": round(ch["start"] + s.start, 2),
                    "end": round(ch["start"] + s.end, 2),
                    "text": text,
                    "words": len(words),
                }
            )
    elapsed = time.perf_counter() - t_inf
    print(
        f"  Inference over {len(chunks)} VAD chunks: {elapsed:.2f}s"
        f" | {len(segments_out)} segments | {word_count} word timings"
    )
    for item in segments_out[:5]:
        print(f"    [{item['start']:.2f}s -> {item['end']:.2f}s] ({item['words']}w) {item['text']}")


def run_hohe_ctc_and_onnx_spike(wav_path: Path, chunks: list[dict[str, float]]) -> None:
    """Benchmark snapwre/hohe-asr-amharic on CPU and verify ONNX export + parity."""
    import onnxruntime as ort
    import torch
    from transformers import AutoModelForCTC, AutoProcessor

    model_id = "snapwre/hohe-asr-amharic"
    onnx_dir = MODELS_DIR / "hohe-asr-amharic-onnx"
    onnx_dir.mkdir(parents=True, exist_ok=True)
    onnx_path = onnx_dir / "model.onnx"

    print("\n=== 4. Hohe Amharic CTC + ONNX Export Spike ===")
    t_load = time.perf_counter()
    processor = AutoProcessor.from_pretrained(model_id)
    model = AutoModelForCTC.from_pretrained(model_id).cpu().eval()
    print(f"  PyTorch CPU model loaded in {time.perf_counter() - t_load:.2f}s")

    audio, _ = sf.read(wav_path, dtype="float32")
    test_chunks = chunks[:4] if len(chunks) >= 4 else chunks

    # PyTorch CPU inference on first few VAD chunks
    t_pt = time.perf_counter()
    pt_texts = []
    pt_first_logits = None
    first_inputs = None
    for idx, ch in enumerate(test_chunks):
        seg_audio = audio[int(ch["start"] * 16000) : int(ch["end"] * 16000)]
        inputs = processor(seg_audio, sampling_rate=16000, return_tensors="pt")
        with torch.inference_mode():
            logits = model(**inputs).logits
        if idx == 0:
            pt_first_logits = logits.numpy()
            first_inputs = inputs
        pred_ids = torch.argmax(logits, dim=-1)
        pt_texts.append((ch["start"], ch["end"], processor.batch_decode(pred_ids)[0].strip()))
    pt_elapsed = time.perf_counter() - t_pt
    print(f"  PyTorch CPU ({len(test_chunks)} chunks): {pt_elapsed:.2f}s")
    for s, e, txt in pt_texts:
        print(f"    [{s:.2f}s -> {e:.2f}s] {txt}")

    # Test ONNX export + parity
    if first_inputs is None:
        print("  Skipped ONNX export (no speech chunks found).")
        return

    print("  Testing ONNX export...")
    try:
        t_exp = time.perf_counter()
        input_names = list(first_inputs.keys())
        dummy_args = tuple(first_inputs[k] for k in input_names)
        dynamic_axes = {k: {0: "batch", 1: "frames"} for k in input_names}
        dynamic_axes["logits"] = {0: "batch", 1: "frames"}

        torch.onnx.export(
            model,
            dummy_args,
            str(onnx_path),
            input_names=input_names,
            output_names=["logits"],
            dynamic_axes=dynamic_axes,
            opset_version=17,
            dynamo=False,
        )
        processor.save_pretrained(str(onnx_dir))
        print(f"  ONNX export succeeded in {time.perf_counter() - t_exp:.2f}s -> {onnx_path}")

        sess = ort.InferenceSession(str(onnx_path), providers=["CPUExecutionProvider"])
        t_ort = time.perf_counter()
        ort_inputs = {k: first_inputs[k].numpy() for k in input_names}
        ort_logits = sess.run(["logits"], ort_inputs)[0]
        ort_elapsed = time.perf_counter() - t_ort
        max_diff = float(np.max(np.abs(pt_first_logits - ort_logits)))
        ort_text = processor.batch_decode(np.argmax(ort_logits, axis=-1))[0].strip()
        print(f"  ORT CPU single-chunk: {ort_elapsed:.3f}s | max logit diff vs PT: {max_diff:.2e}")
        print(f"  ORT decoded chunk 1: {ort_text}")
    except Exception as exc:
        print(f"  ONNX export FAILED: {type(exc).__name__}: {exc}")


def run_gemini_spike() -> None:
    """Optionally test Gemini (default: gemini-3.5-flash-lite) if GEMINI_API_KEY is present."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    print("\n=== 5. Gemini Optional Spike ===")
    if not api_key:
        print("  GEMINI_API_KEY not set — skipping live Gemini API call (local spike complete).")
        return

    from google import genai
    from google.genai import types
    from pydantic import BaseModel

    class Segment(BaseModel):
        start_sec: float
        end_sec: float
        text: str

    class ResponseSchema(BaseModel):
        language: str
        segments: list[Segment]

    model_name = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    client = genai.Client(api_key=api_key)
    for label, path in [("amharic", AMHARIC_WAV), ("oromo", OROMO_WAV), ("tigrinya", TIGRINYA_WAV)]:
        uploaded = client.files.upload(file=str(path))
        try:
            t0 = time.perf_counter()
            resp = client.models.generate_content(
                model=model_name,
                contents=[uploaded, f"Transcribe this {label} audio accurately with timestamps."],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ResponseSchema,
                    temperature=0.1,
                ),
            )
            parsed: ResponseSchema = resp.parsed
            print(f"  [{label}] {time.perf_counter() - t0:.2f}s | {len(parsed.segments)} segments")
            for seg in parsed.segments[:2]:
                print(f"    [{seg.start_sec:.2f}s -> {seg.end_sec:.2f}s] {seg.text}")
        finally:
            client.files.delete(name=uploaded.name)


def main() -> None:
    if not AMHARIC_WAV.exists():
        raise FileNotFoundError(f"Missing sample WAV: {AMHARIC_WAV}")

    env = check_environment()
    chunks = run_silero_vad_spike(AMHARIC_WAV)
    run_whisper_ct2_spike(AMHARIC_WAV, chunks, use_cuda=bool(env["ct2_cuda_devices"]))
    run_hohe_ctc_and_onnx_spike(AMHARIC_WAV, chunks)
    run_gemini_spike()


if __name__ == "__main__":
    main()
