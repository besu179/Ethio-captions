# EthioCaptions

**Transcribe Amharic (አማርኛ), Tigrinya (ትግርኛ), and Afaan Oromoo directly inside Adobe Premiere Pro (2023–2026).**

EthioCaptions is an open-source, FFmpeg-first Adobe Premiere Pro CEP plugin backed by a decoupled local Python engine. It exports **UTF-8 BOM `.srt`**, **`.vtt`**, and unified **`.json`** transcripts (with optional word-level timings ready for After Effects kinetic captions).

---

## Quick Verdict (v1.0 Readiness)

| Area | Status | Notes |
| :--- | :--- | :--- |
| **Premiere Pro Panel (`CEP`)** | Ready | `CSXS 11.0`, `PPRO [23.0,99.9]`, classic-script Vanilla JS (no build step), live-connected |
| **FFmpeg Audio Extraction** | Ready | Zero Media Encoder lag; plain-English blockers & warnings; `WAV/MP3` fallback |
| **Amharic Offline (GPU / CPU)** | Verified | CT2 `float16` (`shook-medium-amharic-2k`) & ONNX CTC (`hohe-asr-amharic`, `RTF 0.426x` CPU) |
| **Online Gemini (`am`/`ti`/`om`)** | Verified | `gemini-3.5-flash-lite`, 2-min overlap chunking + drift clamping + `503`/`429` retry |
| **In-Panel Caption Editor** | Ready | Edit text/times, playhead seek, CPL & duration pills, Split/Merge/Delete, Find & Replace, Cancel |
| **Backend Tests & Lint** | Verified | `ruff` clean, **35/35 `pytest` tests passing** |
| **Release Installer (Windows)** | Built | PyTorch-free PyInstaller bundle + `ffmpeg`/`ffprobe` + fonts (upload `.zip` to GitHub Releases) |

---

## Features

* **Hybrid Local + Online Engines**
  * **Amharic Offline (GPU, `≥ 6 GB VRAM`):** CTranslate2-converted `b1n1yam/shook-medium-amharic-2k` (`faster-whisper`) with word-level timestamps.
  * **Amharic Offline (CPU / low VRAM):** ONNX-exported `snapwre/hohe-asr-amharic` (`wav2vec2-bert` CTC) running fast with zero PyTorch at runtime.
  * **Online BYOK (Amharic, Tigrinya, Afaan Oromoo, Auto-Detect):** Google AI Studio (`gemini-3.5-flash-lite`) with 2-minute overlap chunking, timestamp clamping/rescaling, transient `503`/`429` exponential backoff, and immediate remote file cleanup.
* **FFmpeg-First Audio Extraction (No Media Encoder Lag)**
  * Inspects active timeline tracks and decodes trimmed 16 kHz mono PCM slices via `ffmpeg`, assembling sample-accurate timeline audio in Python.
  * Plain-English **preflight guardrails** block desync-prone edge cases (nested sequences, multicam, speed/reversed clips, offline/synthetic media) with click-to-seek and an external `WAV/MP3` fallback.
* **Script-Aware Caption Formatting**
  * **Ethiopic (`am`, `ti`):** Punctuation-aware 2-line wrapping (`36` CPL target), modern minimal punctuation toggle (strips trailing `።` per cue), automatic `[AMH]` tag stripping, and UTF-8 BOM (`.srt`) output.
  * **Qubee (`om`):** Whitespace-safe wrapping (`42` CPL target) preserving digraphs (`ch`, `dh`, `ny`, `ph`, `sh`) and glottal stops (`'`).
* **In-Panel Caption Editor**
  * Edit text and start/end times, jump Premiere's playhead (`▶`), live per-line CPL & duration pills, Split/Merge/Delete cues, Find & Replace, overwrite protection, persistent dismissible error banner with `Copy details`, and live job `Cancel`.
  * Versioned exports (`_v1.srt`, `_v2.srt`, …) placed into an `EthioCaptions/` folder next to your `.prproj` and imported into a dedicated `EthioCaptions` bin.

---

## Installation (for Other Computers — No Python or Terminal Required)

### Windows
1. Download `EthioCaptions-v1.0.0-Windows.zip` from **GitHub Releases** and extract it.
2. Double-click **`install_windows.bat`** *(no admin prompt required — enables `PlayerDebugMode` for `CSXS.11/12/13`, installs bundled fonts & `.prtextstyle` if present, and copies the CEP panel + standalone backend + `ffmpeg`/`ffprobe` into `%APPDATA%\Adobe\CEP\extensions\EthioCaptions\`)*.
   * *(For unsigned open-source `.bat`/`.exe` files, Windows SmartScreen may ask once: click **More info → Run anyway**.)*
3. Restart Adobe Premiere Pro (2023–2026) and open **Window → Extensions → EthioCaptions**.

### macOS
1. Build the macOS archive on a Mac (`build_backend.py --mode pyinstaller --bundle-ffmpeg --version 1.0.0`), extract it, and run `bash installers/install_mac.command`.
2. Restart Adobe Premiere Pro and open **Window → Extensions → EthioCaptions**.

### Uninstall (Windows)
Run **`uninstall_windows.bat`**. Your saved Gemini API key, downloaded models, and exported caption files are preserved.

### Developer Mode (From This Repo)
```powershell
.\installers\install_windows.bat --dev
```
Creates a safe directory junction pointing to `plugins\premiere-cep\` so edits reload live and uses `backend\.venv`.

---

## Setup Guide

### 1. Online Gemini Mode (Tigrinya, Afaan Oromoo, Auto-Detect, or Amharic Fallback)
1. Get a Google AI Studio API key from [Google AI Studio](https://aistudio.google.com/).
2. Open **Settings (`⚙`)** inside the EthioCaptions panel, paste your key, and click **Save Key** *(stored securely via OS `keyring`: Windows Credential Manager / macOS Keychain)*.
3. Uploaded audio chunks are deleted from Google's Files API immediately after each chunk finishes.

### 2. Local Offline Amharic Models
1. Open **Settings (`⚙`)** → **Local Amharic Models**.
2. Download the model marked **Recommended** for your hardware (`GPU ≥ 6 GB VRAM` or `CPU`). Weights are downloaded on-demand into `%APPDATA%\EthioCaptions\models\` (not bundled in the installer).

### 3. Ethiopic Font Rendering in Premiere Pro
Premiere Pro defaults subtitle tracks to Western fonts (which display Fidäl as `□□□`). After clicking **Add to Timeline**:
1. Select the imported caption track in **Essential Graphics / Properties**.
2. Change the font to an Ethiopic-compatible font such as **Noto Sans Ethiopic** (or **Nokia Pure Headline** if testing with the staged test fonts).

> **Note:** Check font licensing before publicly redistributing proprietary fonts (see [assets/fonts/README.md](assets/fonts/README.md)).

---

## Building the Release Archive

```powershell
# Run lint & tests first (Python 3.12 via uv)
cd backend
uv sync --extra spike --extra dev
.venv\Scripts\ruff.exe check . ..\installers\build_backend.py
.venv\Scripts\pytest.exe -v

# Build standalone PyTorch-free Windows release zip
cd ..
uv pip install --python .\backend\.venv\Scripts\python.exe pyinstaller
.\backend\.venv\Scripts\python.exe .\installers\build_backend.py --mode pyinstaller --bundle-ffmpeg --version 1.0.0
```

* Tip: Pass `--ffmpeg-dir <path-to-ffmpeg-essentials>` to shrink the zip from `~330 MB` to `~150–180 MB`.
* Because GitHub rejects files >100 MB in regular git commits, upload `dist/EthioCaptions-v1.0.0-Windows.zip` under **GitHub → Releases → Create a new release** (it stays git-ignored via `dist/`).

See [docs/QA_MATRIX.md](docs/QA_MATRIX.md) for the full Premiere Pro 2023/2026 QA checklist and [BLUEPRINT.md](BLUEPRINT.md) for architecture details.

---

## Model Attribution & Licensing

* **EthioCaptions source code:** [MIT License](LICENSE).
* **Local Amharic GPU model:** Derived from [`b1n1yam/shook-medium-amharic-2k`](https://huggingface.co/b1n1yam/shook-medium-amharic-2k) (Whisper Medium fine-tune).
* **Local Amharic CPU model:** Derived from [`snapwre/hohe-asr-amharic`](https://huggingface.co/snapwre/hohe-asr-amharic) (`CC-BY-4.0`, attribution required).
* **Voice Activity Detection:** Silero VAD (ONNX, bundled via `faster-whisper`).
* **Recommended Open-Source Fonts:** Google Noto Sans Ethiopic & Noto Sans (SIL Open Font License).

---

## Roadmap

* **v1.0:** Adobe Premiere Pro 2023–2026 CEP plugin (complete)
* **v1.1:** Adobe After Effects adapter (`TranscriptDocument.json` → animated text layers using `words[]`)
* **v1.2:** DaVinci Resolve Python bridge (`DaVinciResolveScript`)
* **v1.3:** CapCut Desktop bridge + optional offline Meta MMS weights for Tigrinya (`tir`) & Afaan Oromoo (`orm`)
