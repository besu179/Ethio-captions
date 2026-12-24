# EthioCaptions

**Transcribe Amharic (አማርኛ), Tigrinya (ትግርኛ), and Afaan Oromoo directly inside Adobe Premiere Pro (2023–2026).**

EthioCaptions is an open-source, FFmpeg-first Adobe Premiere Pro CEP plugin backed by a decoupled local Python engine. It exports **UTF-8 BOM `.srt`**, **`.vtt`**, and unified **`.json`** transcripts (with optional word-level timings ready for After Effects).

---

## Features

* **Hybrid Local + Online Engines**
  * **Amharic Offline (GPU, `≥ 6 GB VRAM`):** CTranslate2-converted `b1n1yam/shook-medium-amharic-2k` (`faster-whisper`) with word-level timestamps.
  * **Amharic Offline (CPU / low VRAM):** ONNX-exported `snapwre/hohe-asr-amharic` (`wav2vec2-bert` CTC) running fast with zero PyTorch at runtime.
  * **Online BYOK (Amharic, Tigrinya, Afaan Oromoo, Auto-Detect):** Google AI Studio (`gemini-3.5-flash-lite`) with 2-minute overlap chunking, timestamp drift clamping/rescaling, transient `503`/`429` retry, and immediate remote file cleanup.
* **FFmpeg-First Audio Extraction (No Media Encoder Lag)**
  * Inspects active timeline tracks and extracts trimmed 16 kHz mono slices via `ffmpeg`, assembling sample-accurate timeline audio in Python.
  * Plain-English **preflight guardrails** block desync-prone edge cases (nested sequences, multicam, speed/reversed clips, offline/synthetic media) with click-to-seek and an external `WAV/MP3` fallback.
* **Script-Aware Caption Formatting**
  * **Ethiopic (`am`, `ti`):** Punctuation-aware 2-line wrapping (`36` CPL target), modern minimal punctuation toggle (strips trailing `።` per cue), automatic `[AMH]` tag stripping, and UTF-8 BOM (`.srt`) output.
  * **Qubee (`om`):** Whitespace-safe wrapping (`42` CPL target) preserving digraphs (`ch`, `dh`, `ny`, `ph`, `sh`) and glottal stops (`'`).
* **In-Panel Caption Editor**
  * Edit text and start/end times, jump Premiere's playhead (`▶`), live per-line CPL & duration pills, Split/Merge/Delete cues, Find & Replace, overwrite protection, and live job `Cancel`.
  * Versioned exports (`_v1.srt`, `_v2.srt`, …) placed into an `EthioCaptions/` folder next to your `.prproj` and imported into a dedicated `EthioCaptions` bin.

---

## Installation

### Windows
1. Download and extract `EthioCaptions-v1.0.0-Windows.zip` (or clone this repo).
2. Double-click `installers\install_windows.bat` *(enables `PlayerDebugMode` for `CSXS.11/12/13`, installs bundled fonts & `.prtextstyle` if present, and copies the CEP panel)*.
   * For development linking back to this repo, run: `installers\install_windows.bat --dev`.
3. Restart Adobe Premiere Pro and open **Window → Extensions → EthioCaptions**.

### macOS
1. Extract the release archive and run `bash installers/install_mac.command` *(or `--dev` for symlinked development)*.
2. Restart Adobe Premiere Pro and open **Window → Extensions → EthioCaptions**.

### Uninstall (Windows)
Run `installers\uninstall_windows.bat`. Your saved API key, downloaded models, and exported caption files are preserved.

---

## Setup Guide

### 1. Online Gemini Mode (Tigrinya, Afaan Oromoo, Auto-Detect, or Amharic Fallback)
1. Get a free/paid API key from [Google AI Studio](https://aistudio.google.com/).
2. Open the **Settings (`⚙`)** drawer inside the EthioCaptions panel, paste your key, and click **Save Key**.
   * Keys are stored in **OS credential storage** (`keyring` → Windows Credential Manager / macOS Keychain).
3. Uploaded audio chunks are deleted from Google's Files API immediately after each chunk finishes.

### 2. Ethiopic Font Rendering in Premiere Pro
Premiere Pro defaults subtitle tracks to Western fonts (which display Fidäl as `□□□`). After clicking **Add to Timeline**:
1. Select the imported caption track in **Essential Graphics / Properties**.
2. Set the font to **Noto Sans Ethiopic** (or select the `EthioCaptions_NotoSansEthiopic` track style once installed from `assets/styles/`).

---

## Development & Verification

```powershell
# Backend tests & lint (Python 3.12 via uv)
cd backend
uv sync --extra spike --extra dev
.venv\Scripts\ruff.exe check . ..\installers\build_backend.py
.venv\Scripts\pytest.exe -v

# Package release archive (source mode or PyTorch-free PyInstaller mode)
cd ..
.\backend\.venv\Scripts\python.exe .\installers\build_backend.py --mode source --version 1.0.0
# Optional standalone binary with bundled ffmpeg/ffprobe:
.\backend\.venv\Scripts\python.exe .\installers\build_backend.py --mode pyinstaller --bundle-ffmpeg --version 1.0.0
```

See [docs/QA_MATRIX.md](docs/QA_MATRIX.md) for the manual Premiere Pro 2023/2026 verification checklist and [BLUEPRINT.md](BLUEPRINT.md) for full architecture details.

---

## Model Attribution & Licensing

* **EthioCaptions source code:** [MIT License](LICENSE).
* **Local Amharic GPU model:** Derived from [`b1n1yam/shook-medium-amharic-2k`](https://huggingface.co/b1n1yam/shook-medium-amharic-2k) (Whisper Medium fine-tune).
* **Local Amharic CPU model:** Derived from [`snapwre/hohe-asr-amharic`](https://huggingface.co/snapwre/hohe-asr-amharic) (`CC-BY-4.0`, attribution required).
* **Voice Activity Detection:** Silero VAD (ONNX, bundled via `faster-whisper`).
* **Bundled Fonts (when added to `assets/fonts/`):** Google Noto Sans Ethiopic & Noto Sans (SIL Open Font License).

---

## Roadmap

* **v1.0:** Adobe Premiere Pro 2023–2026 CEP plugin (complete)
* **v1.1:** Adobe After Effects adapter (`TranscriptDocument.json` → animated text layers using `words[]`)
* **v1.2:** DaVinci Resolve Python bridge (`DaVinciResolveScript`)
* **v1.3:** CapCut Desktop bridge + optional offline Meta MMS weights for Tigrinya (`tir`) & Afaan Oromoo (`orm`)

---

## ስለ EthioCaptions በአማርኛ

**EthioCaptions** በ **Adobe Premiere Pro (2023–2026)** ውስጥ በቀጥታ የ**አማርኛ**፣ **ትግርኛ** እና **አፋን ኦሮሞ** ድምፅን ወደ ፅሁፍ (subtitle/caption) የሚቀይር ነፃ እና ክፍት-ምንጭ (MIT) ፕለጊን ነው።

* **አማርኛ (ያለ ኢንተርኔት / Offline):** በ GPU (`shook-medium-amharic-2k`) ወይም በ CPU (`hohe-asr-amharic`) ያለ ምንም ክፍያ እና ያለ ኢንተርኔት ይሰራል።
* **ትግርኛ፣ አፋን ኦሮሞ እና Auto-Detect (Online):** የራስዎን የ Google AI Studio (Gemini) API ቁልፍ በ Settings (`⚙`) ውስጥ በማስገባት ይጠቀሙ። ቁልፉ በኮምፒውተርዎ Credential Manager ውስጥ በደህንነት ይቀመጣል።
* **የፊደል አቀማመጥ:** የመጣው `.srt` በ UTF-8 BOM ስለሚቀመጥ አማርኛ እና ትግርኛ አይበላሹም። በ Premiere Pro ውስጥ ፊደሉ በትክክል እንዲታይ የ Caption Track ፎንቱን ወደ **Noto Sans Ethiopic** ይቀይሩ።
* **ቀላል ጭነት (Windows):** `installers\install_windows.bat` ን ሁለቴ ጠቅ ያድርጉ፣ Premiere Pro ን ዘግተው ይክፈቱ፣ ከዚያ **Window → Extensions → EthioCaptions** ይክፈቱ።
