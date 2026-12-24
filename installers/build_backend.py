"""Build and stage distributable EthioCaptions packages (PyTorch-free backend + CEP + assets)."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
EXT_SRC = REPO_ROOT / "plugins" / "premiere-cep"
ASSETS_DIR = REPO_ROOT / "assets"
INSTALLERS_DIR = REPO_ROOT / "installers"
DIST_ROOT = REPO_ROOT / "dist"


def _copy_tree(src: Path, dst: Path) -> None:
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(
        src,
        dst,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".venv", ".pytest_cache", ".ruff_cache"),
    )


def _stage_ffmpeg(target_bin_dir: Path, ffmpeg_dir: Path | None) -> list[str]:
    ext = ".exe" if sys.platform == "win32" else ""
    copied: list[str] = []
    target_bin_dir.mkdir(parents=True, exist_ok=True)
    for name in ("ffmpeg", "ffprobe"):
        src: Path | None = None
        if ffmpeg_dir is not None:
            cand = ffmpeg_dir / f"{name}{ext}"
            if cand.exists():
                src = cand
        if src is None:
            found = shutil.which(name)
            if found:
                src = Path(found)
        if src is not None and src.exists():
            shutil.copy2(src, target_bin_dir / f"{name}{ext}")
            copied.append(f"{name}{ext}")
    return copied


def _build_pyinstaller(stage_backend_dir: Path) -> Path:
    pyinstaller = shutil.which("pyinstaller") or str(
        BACKEND_DIR / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / "pyinstaller"
    )
    if not Path(pyinstaller).exists() and not shutil.which(pyinstaller):
        raise RuntimeError(
            "PyInstaller not installed. Install it into backend/.venv "
            "(`uv pip install pyinstaller`) or pass --mode source."
        )

    work_dir = DIST_ROOT / "_pyinstaller_work"
    dist_dir = DIST_ROOT / "_pyinstaller_dist"
    cmd = [
        pyinstaller,
        "--noconfirm",
        "--clean",
        "--onedir",
        "--name",
        "ethiocaptions-backend",
        "--distpath",
        str(dist_dir),
        "--workpath",
        str(work_dir),
        "--specpath",
        str(work_dir),
        "--paths",
        str(BACKEND_DIR),
        # Keep the shipped runtime PyTorch-free (CT2 + ONNX Runtime only)
        "--exclude-module",
        "torch",
        "--exclude-module",
        "torchvision",
        "--exclude-module",
        "torchaudio",
        "--exclude-module",
        "pytest",
        "--exclude-module",
        "ruff",
        str(BACKEND_DIR / "app" / "main.py"),
    ]
    subprocess.run(cmd, check=True)
    built_dir = dist_dir / "ethiocaptions-backend"
    _copy_tree(built_dir, stage_backend_dir)
    return stage_backend_dir


def main() -> None:
    parser = argparse.ArgumentParser(description="Package EthioCaptions v1.0 release")
    parser.add_argument(
        "--mode",
        choices=("source", "pyinstaller"),
        default="source",
        help="'source' stages CEP + backend source for uv; 'pyinstaller' builds standalone binary",
    )
    parser.add_argument(
        "--bundle-ffmpeg",
        action="store_true",
        help="Copy ffmpeg/ffprobe into the staged backend/bin/ directory",
    )
    parser.add_argument(
        "--ffmpeg-dir",
        type=Path,
        default=None,
        help="Optional explicit directory containing static ffmpeg/ffprobe binaries",
    )
    parser.add_argument(
        "--version",
        default="1.0.0",
        help="Release version label for output zip archive",
    )
    args = parser.parse_args()

    plat_label = "Windows" if sys.platform == "win32" else ("macOS" if sys.platform == "darwin" else "Linux")
    stage_root = DIST_ROOT / f"EthioCaptions-v{args.version}-{plat_label}"
    if stage_root.exists():
        shutil.rmtree(stage_root)
    stage_root.mkdir(parents=True, exist_ok=True)

    # 1. Stage CEP extension
    ext_dst = stage_root / "premiere-cep"
    _copy_tree(EXT_SRC, ext_dst)

    # 2. Stage backend (binary or uv-ready source)
    if args.mode == "pyinstaller":
        backend_dst = _build_pyinstaller(ext_dst / "backend")
    else:
        backend_dst = stage_root / "backend"
        backend_dst.mkdir(parents=True, exist_ok=True)
        _copy_tree(BACKEND_DIR / "app", backend_dst / "app")
        shutil.copy2(BACKEND_DIR / "pyproject.toml", backend_dst / "pyproject.toml")
        shutil.copy2(BACKEND_DIR / ".python-version", backend_dst / ".python-version")
        if (BACKEND_DIR / "uv.lock").exists():
            shutil.copy2(BACKEND_DIR / "uv.lock", backend_dst / "uv.lock")

    # 3. Optionally bundle ffmpeg & ffprobe
    if args.bundle_ffmpeg:
        copied = _stage_ffmpeg(backend_dst / "bin", args.ffmpeg_dir)
        print(f"Bundled media tools: {copied or 'none found'}")

    # 4. Stage fonts, text styles, and installer scripts
    if ASSETS_DIR.exists():
        _copy_tree(ASSETS_DIR, stage_root / "assets")
    for script_name in ("install_windows.bat", "uninstall_windows.bat", "install_mac.command"):
        src = INSTALLERS_DIR / script_name
        if src.exists():
            shutil.copy2(src, stage_root / script_name)

    # 5. Create zip archive
    zip_path = DIST_ROOT / f"EthioCaptions-v{args.version}-{plat_label}.zip"
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in stage_root.rglob("*"):
            if file_path.is_file():
                zf.write(file_path, file_path.relative_to(DIST_ROOT))

    print(f"Staged folder: {stage_root}")
    print(f"Release archive: {zip_path} ({zip_path.stat().st_size / (1024 * 1024):.1f} MB)")


if __name__ == "__main__":
    main()
