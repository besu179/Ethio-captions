"""PyTorch-free hardware detection (CUDA VRAM, Apple Silicon, CPU/RAM) and engine advisor."""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys

import psutil
from pydantic import BaseModel

GPU_WHISPER_MIN_VRAM_MB = 6000


class HardwareReport(BaseModel):
    """Summary of host compute capabilities returned by GET /hardware."""

    os_name: str
    arch: str
    cpu_cores: int
    ram_gb: float
    is_apple_silicon: bool
    cuda_available: bool
    gpu_name: str | None = None
    total_vram_mb: int = 0
    free_vram_mb: int = 0
    ct2_cuda_devices: int = 0
    recommended_local_engine: str


def _probe_nvidia_smi() -> tuple[str | None, int, int]:
    """Query GPU name, total VRAM (MB), and free VRAM (MB) via nvidia-smi."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None, 0, 0
    try:
        proc = subprocess.run(
            [
                exe,
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return None, 0, 0
        first_line = proc.stdout.strip().splitlines()[0]
        parts = [p.strip() for p in first_line.split(",")]
        if len(parts) < 3:
            return None, 0, 0
        return parts[0], int(float(parts[1])), int(float(parts[2]))
    except Exception:
        return None, 0, 0


def _probe_ct2_cuda_count() -> int:
    try:
        from app.engines.local_whisper import register_cuda_dlls

        register_cuda_dlls()
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


def detect_hardware() -> HardwareReport:
    """Inspect system CPU, RAM, Apple Silicon, and NVIDIA CUDA capabilities."""
    cpu_cores = os.cpu_count() or 1
    try:
        ram_gb = round(psutil.virtual_memory().total / (1024**3), 1)
    except Exception:
        ram_gb = 0.0

    is_apple_silicon = sys.platform == "darwin" and platform.machine().lower() == "arm64"
    gpu_name, total_vram_mb, free_vram_mb = _probe_nvidia_smi()
    ct2_cuda_devices = _probe_ct2_cuda_count() if gpu_name else 0
    cuda_available = bool(gpu_name and total_vram_mb > 0 and ct2_cuda_devices > 0)

    recommended = (
        "local_whisper"
        if cuda_available and total_vram_mb >= GPU_WHISPER_MIN_VRAM_MB
        else "local_ctc"
    )
    return HardwareReport(
        os_name=platform.system(),
        arch=platform.machine(),
        cpu_cores=cpu_cores,
        ram_gb=ram_gb,
        is_apple_silicon=is_apple_silicon,
        cuda_available=cuda_available,
        gpu_name=gpu_name,
        total_vram_mb=total_vram_mb,
        free_vram_mb=free_vram_mb,
        ct2_cuda_devices=ct2_cuda_devices,
        recommended_local_engine=recommended,
    )
