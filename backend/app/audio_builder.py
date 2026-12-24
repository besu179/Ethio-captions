"""FFprobe validation, per-slice FFmpeg decode, and sample-accurate timeline WAV assembly."""

from __future__ import annotations

import json
import math
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf

from app.schemas import AudioBuildResult, ClipSlice, TimelineIssue, TimelineManifest


class AudioBuildError(RuntimeError):
    """Raised when timeline/audio preflight or FFmpeg decoding fails."""

    def __init__(self, message: str, blockers: list[TimelineIssue] | None = None) -> None:
        super().__init__(message)
        self.blockers = blockers or []


@dataclass(frozen=True, slots=True)
class AudioProbeInfo:
    """Basic metadata for a source media file's primary audio stream."""

    codec_name: str
    sample_rate: int
    channels: int
    duration_sec: float | None = None


def find_binary(name: str, explicit: str | None = None) -> str:
    """Resolve an FFmpeg/FFprobe executable path (explicit -> bundled -> PATH)."""
    if explicit:
        explicit_path = Path(explicit)
        if explicit_path.exists():
            return str(explicit_path)
        found = shutil.which(explicit)
        if found:
            return found
        raise AudioBuildError(f"Configured binary not found: {explicit}")

    import sys

    ext = ".exe" if sys.platform == "win32" else ""
    bundled_candidates = [
        Path(sys.executable).resolve().parent / "bin" / f"{name}{ext}",
        Path(sys.executable).resolve().parent / f"{name}{ext}",
        Path(__file__).resolve().parents[1] / "bin" / f"{name}{ext}",
    ]
    for cand in bundled_candidates:
        if cand.exists() and cand.is_file():
            return str(cand)

    found = shutil.which(name)
    if found:
        return found
    raise AudioBuildError(f"Required binary '{name}' not found on PATH.")


def probe_audio_stream(
    media_path: str | Path,
    *,
    ffprobe_bin: str | None = None,
    track: str = "",
    clip_name: str = "",
) -> AudioProbeInfo:
    """Validate that media_path exists and exposes at least one readable audio stream."""
    path = Path(media_path)
    label = clip_name or path.name
    if not path.exists() or not path.is_file():
        issue = TimelineIssue(
            code="OFFLINE_MEDIA",
            track=track,
            clip_name=label,
            message=f"Media file for '{label}' is offline or missing on disk: {path}",
        )
        raise AudioBuildError(issue.message, blockers=[issue])

    exe = find_binary("ffprobe", ffprobe_bin)
    cmd = [
        exe,
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=codec_name,sample_rate,channels:format=duration",
        "-of",
        "json",
        str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
        issue = TimelineIssue(
            code="UNSUPPORTED_CODEC",
            track=track,
            clip_name=label,
            message=f"FFprobe could not inspect '{label}': {detail}",
        )
        raise AudioBuildError(issue.message, blockers=[issue])

    try:
        payload = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        issue = TimelineIssue(
            code="UNSUPPORTED_CODEC",
            track=track,
            clip_name=label,
            message=f"FFprobe returned invalid metadata for '{label}': {exc}",
        )
        raise AudioBuildError(issue.message, blockers=[issue]) from exc

    streams = payload.get("streams") or []
    if not streams:
        issue = TimelineIssue(
            code="NO_AUDIO_STREAM",
            track=track,
            clip_name=label,
            message=f"File '{label}' has no readable audio stream.",
        )
        raise AudioBuildError(issue.message, blockers=[issue])

    first = streams[0]
    raw_duration = (payload.get("format") or {}).get("duration")
    try:
        duration_sec = float(raw_duration) if raw_duration is not None else None
    except (TypeError, ValueError):
        duration_sec = None

    return AudioProbeInfo(
        codec_name=str(first.get("codec_name", "unknown")),
        sample_rate=int(first.get("sample_rate") or 0),
        channels=int(first.get("channels") or 0),
        duration_sec=duration_sec,
    )


def _decode_slice_to_wav(
    clip: ClipSlice,
    output_slice_wav: Path,
    *,
    ffmpeg_exe: str,
    sample_rate: int,
) -> None:
    """Decode one trimmed ClipSlice to mono PCM-16 WAV at sample_rate."""
    duration = clip.source_duration_sec
    cmd = [
        ffmpeg_exe,
        "-y",
        "-ss",
        f"{clip.source_in_sec:.6f}",
        "-t",
        f"{duration:.6f}",
        "-i",
        clip.media_path,
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        "-loglevel",
        "error",
        str(output_slice_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not output_slice_wav.exists():
        detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
        issue = TimelineIssue(
            code="UNSUPPORTED_CODEC",
            track=clip.track_name,
            clip_name=clip.clip_name,
            message=f"FFmpeg could not decode '{clip.clip_name}': {detail}",
        )
        raise AudioBuildError(issue.message, blockers=[issue])


def _has_overlapping_clips(clips: list[ClipSlice]) -> bool:
    """Return True if any two clips overlap on the timeline (>10ms tolerance)."""
    ordered = sorted(clips, key=lambda c: c.timeline_start_sec)
    for prev, curr in zip(ordered, ordered[1:], strict=False):
        if curr.timeline_start_sec < prev.timeline_end_sec - 0.01:
            return True
    return False


def _has_warning_code(warnings: list[TimelineIssue], code: str) -> bool:
    return any(w.code == code for w in warnings)


def build_timeline_wav(
    manifest: TimelineManifest,
    output_wav: Path,
    *,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    sample_rate: int = 16000,
) -> AudioBuildResult:
    """Validate manifest clips, decode each slice via FFmpeg, and assemble timeline PCM WAV."""
    if manifest.status == "blocked" or manifest.blockers:
        msg = (
            manifest.blockers[0].message
            if manifest.blockers
            else "Timeline preflight blocked transcription."
        )
        raise AudioBuildError(msg, blockers=list(manifest.blockers))

    if not manifest.clips:
        issue = TimelineIssue(
            code="EMPTY_TIMELINE",
            message="No active audio clips found in the selected range/track.",
        )
        raise AudioBuildError(issue.message, blockers=[issue])

    ffmpeg_exe = find_binary("ffmpeg", ffmpeg_bin)
    ffprobe_exe = find_binary("ffprobe", ffprobe_bin)

    warnings = list(manifest.warnings)
    probe_cache: dict[str, AudioProbeInfo] = {}
    for clip in manifest.clips:
        if clip.media_path not in probe_cache:
            info = probe_audio_stream(
                clip.media_path,
                ffprobe_bin=ffprobe_exe,
                track=clip.track_name,
                clip_name=clip.clip_name,
            )
            probe_cache[clip.media_path] = info
            if info.channels > 2 and not _has_warning_code(warnings, "MULTI_CHANNEL_DOWNMIX"):
                warnings.append(
                    TimelineIssue(
                        code="MULTI_CHANNEL_DOWNMIX",
                        track=clip.track_name,
                        clip_name=clip.clip_name,
                        message=(
                            f"Multi-channel audio ({info.channels} ch) detected in "
                            f"'{clip.clip_name}' — FFmpeg will downmix all channels to mono."
                        ),
                    )
                )

    if _has_overlapping_clips(manifest.clips) and not _has_warning_code(
        warnings, "OVERLAPPING_TRACKS"
    ):
        warnings.append(
            TimelineIssue(
                code="OVERLAPPING_TRACKS",
                message=(
                    "Overlapping audio clips detected on the timeline. "
                    "Muting music beds or selecting a single Dialogue track improves accuracy."
                ),
            )
        )

    total_duration = manifest.duration_sec
    total_samples = max(1, math.ceil(total_duration * sample_rate))
    mix_buffer = np.zeros(total_samples, dtype=np.float32)

    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ethio_slices_") as tmp_dir:
        tmp_root = Path(tmp_dir)
        for idx, clip in enumerate(manifest.clips):
            slice_wav = tmp_root / f"slice_{idx}.wav"
            _decode_slice_to_wav(clip, slice_wav, ffmpeg_exe=ffmpeg_exe, sample_rate=sample_rate)

            samples, sr = sf.read(slice_wav, dtype="float32")
            if sr != sample_rate:
                raise AudioBuildError(f"Expected {sample_rate}Hz slice, got {sr}Hz")
            if samples.ndim > 1:
                samples = samples.mean(axis=1)

            offset = round((clip.timeline_start_sec - manifest.range_start_sec) * sample_rate)
            if offset >= total_samples or len(samples) == 0:
                continue
            if offset < 0:
                samples = samples[-offset:]
                offset = 0

            write_len = min(len(samples), total_samples - offset)
            mix_buffer[offset : offset + write_len] += samples[:write_len]

    peak = float(np.max(np.abs(mix_buffer))) if len(mix_buffer) else 0.0
    if peak > 1.0:
        mix_buffer *= 0.99 / peak

    sf.write(output_wav, np.clip(mix_buffer, -1.0, 1.0), sample_rate, subtype="PCM_16")
    return AudioBuildResult(
        wav_path=output_wav,
        duration_sec=total_samples / float(sample_rate),
        source_origin_sec=manifest.range_start_sec,
        sample_rate=sample_rate,
        warnings=warnings,
    )


def extract_external_audio(
    audio_path: str | Path,
    output_wav: Path,
    *,
    ffmpeg_bin: str | None = None,
    ffprobe_bin: str | None = None,
    sample_rate: int = 16000,
) -> AudioBuildResult:
    """Validate and convert any external audio/video file to 16kHz mono PCM-16 WAV."""
    path = Path(audio_path)
    info = probe_audio_stream(path, ffprobe_bin=ffprobe_bin, clip_name=path.name)
    warnings: list[TimelineIssue] = []
    if info.channels > 2:
        warnings.append(
            TimelineIssue(
                code="MULTI_CHANNEL_DOWNMIX",
                clip_name=path.name,
                message=(
                    f"Multi-channel audio ({info.channels} ch) detected in '{path.name}' "
                    "— downmixing to mono."
                ),
            )
        )

    ffmpeg_exe = find_binary("ffmpeg", ffmpeg_bin)
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        ffmpeg_exe,
        "-y",
        "-i",
        str(path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s16le",
        "-loglevel",
        "error",
        str(output_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not output_wav.exists():
        detail = (proc.stderr or proc.stdout).strip() or f"exit code {proc.returncode}"
        issue = TimelineIssue(
            code="UNSUPPORTED_CODEC",
            clip_name=path.name,
            message=f"FFmpeg could not decode '{path.name}': {detail}",
        )
        raise AudioBuildError(issue.message, blockers=[issue])

    meta = sf.info(output_wav)
    return AudioBuildResult(
        wav_path=output_wav,
        duration_sec=float(meta.duration),
        source_origin_sec=0.0,
        sample_rate=sample_rate,
        warnings=warnings,
    )
