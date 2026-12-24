# EthioCaptions — End-to-End Project Blueprint

> **Status:** v1.0 Implementation Complete — Ready for Manual QA & Release ([docs/QA_MATRIX.md](docs/QA_MATRIX.md))  
> **Scope:** v1.0 Adobe Premiere Pro 2023–2026 Plugin (with shared backend ready for v1.1 After Effects, v1.2 DaVinci Resolve, v1.3 CapCut Desktop)  
> **Languages:** Amharic (`am` / አማርኛ), Tigrinya (`ti` / ትግርኛ), Afaan Oromoo (`om`), and Auto-Detect (`auto`)  
> **License Target:** MIT (Open Source; attribution preserved for CC-BY-4.0 model derivatives)

---

## 1. Vision & Core Architectural Principles

**EthioCaptions** gives video editors an integrated, zero-terminal workflow inside Adobe Premiere Pro (and later After Effects, DaVinci Resolve, and CapCut) to transcribe **Amharic**, **Tigrinya**, and **Afaan Oromoo** audio into timeline-ready subtitles.

### Architectural Invariants
1. **Strict NLE Decoupling:** Zero Adobe/Premiere logic lives inside `backend/`. All NLE plugins are thin UI + timeline adapters talking to a standalone local Python FastAPI service over `127.0.0.1`.
2. **FFmpeg-First Audio Extraction (No Adobe Media Encoder):** Premiere’s ExtendScript (`premiere.jsx`) inspects the timeline and hands clip slices to Python + `ffmpeg` rather than launching Adobe Media Encoder. Edge cases that cannot be faithfully reconstructed by `ffmpeg` are explicitly **blocked** (hard deny) or **flagged** (warn & proceed) before transcription begins.
3. **VAD-First Timestamp Integrity:** All three transcription engines (local Whisper, local CTC, and online Gemini) sit behind a unified **Silero VAD** chunking/alignment layer so timestamps remain sample-accurate across long sequences (30+ minutes) and non-timestamped CTC models.
4. **Edit-Before-Insert UX:** Premiere Pro's ExtendScript API cannot cleanly rewrite individual caption blocks after `createCaptionTrack()`. Therefore, editors review and correct names, slang, and punctuation inside an editable panel table *before* committing `.srt` to the timeline.
5. **Dual-Format Output:** Every run emits both `.srt` (`utf-8-sig` BOM for Premiere) and a standardized `.json` transcript (consumed by v1.1 After Effects animated text layers and v1.2+ NLE adapters).

---

## 2. System Architecture & Lifecycle

```text
┌────────────────────────────────────────────────────────────────────────────┐
│ Adobe Premiere Pro (Windows / macOS)                                       │
│                                                                            │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │ CEP Panel: plugins/premiere-cep/ (CSXS.11 & CSXS.12, --enable-nodejs)│  │
│  │                                                                      │  │
│  │  client/ (HTML/CSS/JS UI)                                            │  │
│  │   ├─ Lifecycle Manager (Node child_process) -> spawns/kills backend  │  │
│  │   ├─ Settings & Model Manager (API key, Local weights progress)      │  │
│  │   ├─ Preflight Gate (Blockers / Warnings UI + External WAV fallback) │  │
│  │   └─ Inline Caption Editor -> triggers Add to Timeline               │  │
│  │                                                                      │  │
│  │  host/premiere.jsx (ExtendScript)                                    │  │
│  │   ├─ inspectTimelineAudio() -> Clip manifest + Blockers/Warnings     │  │
│  │   └─ importSrtToTrack()     -> EthioCaptions bin + CaptionTrack      │  │
│  └──────────────────────────┬───────────────────────────────────────────┘  │
└─────────────────────────────┼──────────────────────────────────────────────┘
                              │ HTTP (127.0.0.1:<dynamic-port>)
                              ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ Standalone Python Engine: backend/ (FastAPI + Uvicorn)                     │
│                                                                            │
│  1. audio_builder.py  ──► ffprobe + ffmpeg slice decode + NumPy WAV mix    │
│  2. vad.py            ──► Silero VAD ONNX (speech boundaries & chunks)     │
│  3. engines/                                                               │
│      ├─ local_whisper.py  (Amharic GPU: b1n1yam/shook-medium-amharic-2k)   │
│      ├─ local_ctc.py      (Amharic CPU: snapwre/hohe-asr-amharic)          │
│      └─ gemini.py         (Online BYOK: gemini-3.5-flash-lite via google-genai) │
│  4. formatter.py      ──► Script-aware wrapping (Ethiopic vs Qubee) + BOM  │
└────────────────────────────────────────────────────────────────────────────┘
```

### Runtime Lifecycle (Silent Startup & Clean Shutdown)
1. **Panel Open:** Node.js in the CEP panel checks for an available localhost port in `8765–8780` (avoiding collisions across multiple Premiere windows or stale processes).
2. **Spawn Backend:** Node spawns the backend executable/runtime passing `--port <port> --parent-pid <premiere_or_cep_pid>`.
3. **Orphan Watchdog:** A background thread inside FastAPI polls whether `parent-pid` is still alive every 5 seconds; if Premiere crashes or quits unexpectedly, the backend shuts down cleanly and deletes temporary files.
4. **Hardware & Config Probe:** Panel calls `GET /health`, `GET /hardware`, and `GET /settings` on startup.
5. **Cross-Platform App Data & Secure Key Storage:**
   * Settings, logs, and model caches live via `platformdirs` in `%APPDATA%\EthioCaptions\` (Windows) or `~/Library/Application Support/EthioCaptions/` (macOS).
   * The Gemini API key is stored via OS credential storage (`keyring` → Windows Credential Manager / macOS Keychain, with local JSON fallback only if headless/unavailable).

---

## 3. Repository Structure

```text
ethio-captions/
├── BLUEPRINT.md                     # Master project blueprint (this document)
├── .gitignore                       # Ignores samples/, *.mp4, *.wav, .venv/, models/
├── README.md                        # Bilingual English/Amharic docs + demo GIF
├── LICENSE                          # MIT License
├── samples/                         # Git-ignored local test clips & 16kHz WAVs
├── backend/                         # NLE-agnostic Python transcription server (Python 3.12 via uv)
│   ├── pyproject.toml               # Dependencies (uv) & Python 3.12 pin
│   ├── .python-version              # 3.12
│   ├── scripts/
│   │   └── phase0_spike.py          # Phase 0 VAD, CT2/ONNX conversion & accuracy benchmark
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                  # FastAPI app, routes, SSE job/download streams
│   │   ├── config.py                # platformdirs paths, keyring API key storage, port/PID watchdog
│   │   ├── hardware.py              # NVIDIA CUDA VRAM, Apple Silicon, & CPU RAM detector
│   │   ├── schemas.py               # Pydantic models (TimelineManifest, CaptionSegment + words[], etc.)
│   │   ├── audio_builder.py         # ffprobe validation, ffmpeg slice extraction, NumPy timeline mix
│   │   ├── vad.py                   # Silero VAD ONNX segmentation & chunk-offset stitching
│   │   ├── formatter.py             # Script-aware line wrapper (Ethiopic/Qubee), hygiene, BOM SRT & JSON
│   │   ├── model_manager.py         # On-demand Hugging Face downloader + progress reporting + SHA check
│   │   └── engines/
│   │       ├── __init__.py
│   │       ├── base.py              # Abstract BaseTranscriber interface
│   │       ├── local_whisper.py     # GPU Amharic (b1n1yam/shook-medium-amharic-2k CT2)
│   │       ├── local_ctc.py         # CPU Amharic (snapwre/hohe-asr-amharic ONNX/CTC)
│   │       └── gemini.py            # Online BYOK (google-genai / gemini-3.5-flash-lite)
│   └── tests/
│       ├── fixtures/                # Short Amharic, Tigrinya, Afaan Oromoo & mixed test clips
│       ├── test_audio_builder.py
│       ├── test_vad.py
│       ├── test_formatter.py
│       ├── test_engines.py
│       └── test_api.py
├── plugins/
│   └── premiere-cep/                # v1.0 Adobe Premiere Pro CEP Extension (Vanilla JS)
│       ├── CSXS/
│       │   └── manifest.xml         # PPRO [23.0,99.9], CSXS 11.0 (2023–2026), --enable-nodejs
│       ├── client/
│       │   ├── index.html
│       │   ├── styles.css           # Adobe Spectrum-inspired dark/light theme + Ethiopic font CSS
│       │   ├── lib/
│       │   │   └── CSInterface.js   # Official Adobe CEP CSInterface
│       │   └── js/
│       │       ├── main.js          # App state, workflow orchestration, SSE progress updates
│       │       ├── backend_mgr.js   # Port probe, spawn/shutdown, retry/health polling
│       │       ├── preflight_ui.js  # Blocker / Warning modal & external WAV fallback picker
│       │       └── editor_ui.js     # Inline editable caption table, split/merge, jump-to-timecode
│       └── host/
│           └── premiere.jsx         # Timeline audio inspection, playhead seek, versioned SRT bin/track import
├── assets/
│   ├── fonts/
│   │   ├── NotoSansEthiopic-Regular.ttf
│   │   ├── NotoSansEthiopic-Bold.ttf
│   │   └── NotoSans-Regular.ttf     # Clean Qubee Latin glyph coverage
│   └── styles/
│       └── EthioCaptions_NotoSansEthiopic.prtextstyle
├── installers/
│   ├── build_backend.py             # Packaging script (backend + static ffmpeg/ffprobe)
│   ├── install_windows.bat          # PlayerDebugMode (CSXS.11 & 12), font + .prtextstyle install, extension copy
│   └── install_mac.command          # defaults write + killall cfprefsd, font + .prtextstyle install, extension copy
└── docs/                            # Future v1.1+ integration notes (AE, Resolve, CapCut)
```

---

## 4. Data Contracts & Backend API Specification

### 4.1 Timeline Inspection Contract (`premiere.jsx` → Panel → Backend)

```json
{
  "sequence_name": "Podcast_Ep12",
  "range_mode": "in_out",
  "track_filter": "track_0",
  "range_start_sec": 12.500,
  "range_end_sec": 1845.200,
  "status": "warn",
  "blockers": [],
  "warnings": [
    {
      "code": "AUDIO_EFFECTS_IGNORED",
      "track": "A1",
      "clip_name": "Host_Mic.wav",
      "timecode": "00:00:12:15",
      "message": "Clip has Premiere audio effects/volume keyframes that FFmpeg will ignore."
    }
  ],
  "clips": [
    {
      "media_path": "D:/Footage/Host_Mic.wav",
      "track_index": 0,
      "track_name": "A1",
      "clip_name": "Host_Mic.wav",
      "timeline_start_sec": 12.500,
      "timeline_end_sec": 920.000,
      "source_in_sec": 4.200,
      "source_out_sec": 911.700,
      "has_effects": true
    }
  ]
}
```

### 4.2 Unified Transcript & Caption Schema (`schemas.py`)

```json
{
  "version": "1.0",
  "language": "am",
  "engine": "local_whisper",
  "source_origin_sec": 12.500,
  "duration_sec": 1832.700,
  "segments": [
    {
      "id": 1,
      "start": 0.40,
      "end": 3.15,
      "text": "ሰላም እንዴት ናችሁ ዛሬ ስለ ቴክኖሎጂ እንወያያለን።",
      "lines": [
        "ሰላም እንዴት ናችሁ ዛሬ",
        "ስለ ቴክኖሎጂ እንወያያለን።"
      ],
      "confidence": 0.94,
      "words": [
        { "word": "ሰላም", "start": 0.40, "end": 0.78 }
      ]
    }
  ]
}
```
*Note:* `start` and `end` inside `segments` are relative to `source_origin_sec` (so `.srt` cues always start cleanly from `00:00:00,000`, and `premiere.jsx` places the `.srt` caption track at `source_origin_sec` on the Premiere timeline). `words` is optional (`[]` when an engine does not emit word-level timings) so v1.1 After Effects kinetic text animations require zero schema changes later.

### 4.3 FastAPI Endpoints (`main.py`)

| Method | Endpoint | Purpose |
| :--- | :--- | :--- |
| `GET` | `/health` | Returns `{ status: "ok", version, parent_pid }` |
| `GET` | `/hardware` | Returns CUDA availability, GPU name, free/total VRAM MB, Apple Silicon MPS flag, CPU cores/RAM, and recommended local Amharic engine |
| `GET` | `/settings` | Returns masked Gemini key status (`has_api_key: bool`), default CPL preferences, and cached model status |
| `PUT` | `/settings` | Saves/clears Gemini API key and user preferences in OS app-data config |
| `GET` | `/models` | Lists local Amharic models, download status (`not_installed \| downloading \| ready`), disk size, and target cache path |
| `POST` | `/models/download` | Starts background Hugging Face download for selected local model (`shook-medium-amharic-2k` or `hohe-asr-amharic`) |
| `GET` | `/models/download/{job_id}/events` | Server-Sent Events (SSE) stream reporting `%` progress, MB downloaded, and completion/error |
| `POST` | `/transcribe` | Accepts either `timeline_manifest` OR `external_audio_path` + `language` (`am\|ti\|om\|auto`), `engine` (`auto_local\|local_whisper\|local_ctc\|gemini`), `keep_english_loanwords: bool`, and `cpl_override`. Returns `job_id`. |
| `GET` | `/jobs/{job_id}/events` | SSE stream reporting stage progress (`validating_audio`, `extracting_slices`, `vad_chunking`, `transcribing 4/18`, `formatting`, `done`) and final `TranscriptDocument` |
| `POST` | `/export` | Takes edited `segments[]` + `output_dir` + `base_name` and writes formatted UTF-8 BOM `.srt`, `.vtt`, and `.json` |

---

## 5. FFmpeg Audio Extraction & Edge-Case Guardrail Spec

### 5.1 Premiere Timeline Inspection (`premiere.jsx`)
1. **Determine `[rangeStart, rangeEnd]`:**
   * If `In/Out Points`: read `seq.getInPointAsTime().seconds` and `seq.getOutPointAsTime().seconds`. Verify `out > in` (otherwise deny with *"Invalid In/Out range"*).
   * If `Entire Sequence`: `rangeStart = 0.0`, `rangeEnd` derived from the latest `clip.end.seconds` across active tracks (or `seq.end` ticks converted via `ticksPerSecond`).
2. **Iterate Target Audio Tracks:**
   * Filter by user selection: `all_unmuted`, `track_index`, or `selected_clips`.
   * Skip tracks where `track.isMuted()` is `true` (unless explicitly targeted, in which case warn/deny if muted).
   * Iterate `track.clips[j]`:
     * Skip clips where `clip.disabled === true`.
     * Skip clips completely outside `[rangeStart, rangeEnd]`.
     * If partially overlapping `[rangeStart, rangeEnd]`, clamp `timeline_start`/`timeline_end` and adjust `source_in`/`source_out` proportionally by the clipped delta.

### 5.2 Edge-Case Enforcement Matrix

#### Hard Deny (`status = "blocked"` — Transcription Refused)
If **any** active clip inside the target range triggers one of these conditions, `premiere.jsx` (or `audio_builder.py` preflight) halts and displays exact track/clip/timecode guidance alongside the **"Or Transcribe Exported WAV/MP3"** fallback button:

1. **Empty / Silent Selection:** Zero enabled, unmuted clips overlap `[rangeStart, rangeEnd]`.
2. **Nested Sequence:** `clip.projectItem.isSequence() === true`. *(Reason: `getMediaPath()` does not yield an audio stream on disk; flattening requires recursive rendering.)*
3. **Multicam Clip:** `clip.projectItem.isMulticamClip() === true`. *(Reason: active camera audio angle cannot be reliably resolved without Premiere's renderer.)*
4. **Speed Modification or Reversed Clip:** `clip.isSpeedReversed() === 1` OR `Math.abs(clip.getSpeed() - 1.0) > 0.01`. *(Reason: raw `ffmpeg` extraction without time-stretching would desync captions from the timeline.)*
5. **Offline / Synthetic / Dynamic Link Media:** `clip.projectItem.getMediaPath()` is empty, file does not exist on disk, or media is a Premiere synthetic generator / After Effects `.aep` Dynamic Link comp.
6. **Decode Failure / No Audio Stream:** `ffprobe` detects zero audio streams or an unsupported proprietary codec when probing the source file.

#### Warn & Proceed (`status = "warn"` — Non-Blocking Yellow Banner)
1. **Premiere Audio Effects / Volume Keyframes:** `clip.components` contains audio effects other than standard default Volume/Panner, or volume automation exists. *Tip: "FFmpeg reads raw source audio; Premiere DeNoise/EQ/keyframes won't be applied."*
2. **Overlapping Unmuted Tracks (e.g., Speech + Music):** Two or more active slices overlap in timeline time. *Tip: "Overlapping tracks detected (e.g., A1 + A2). Selecting only your Dialogue track improves accuracy."*
3. **Multi-Channel Audio (`channels > 2`):** `ffprobe` detects >2 channels (e.g., 4–8ch field recorder polyphonic WAV). *Tip: "Multi-channel audio will be downmixed to mono; soloing/isolating the mic channel is recommended if background tracks are noisy."*
4. **Long Sequence in Online Gemini Mode (`duration > 900s`):** Alerts the user that the sequence exceeds 15 minutes and will be chunked cleanly across multiple Gemini requests.

### 5.3 Slice-and-Assemble Pipeline (`audio_builder.py`)
1. Run `ffprobe -v error -select_streams a -show_entries stream=channels,codec_name,sample_rate -of json "<mediaPath>"` once per unique `mediaPath` (cached within the job).
2. For each clip slice, decode trimmed mono 16 kHz PCM to a temp raw/WAV file:
   ```bash
   ffmpeg -y -ss <source_in_sec> -t <duration_sec> -i "<mediaPath>" -vn -ac 1 -ar 16000 -c:a pcm_s16le "<slice_i.wav>"
   ```
   *(Running `ffmpeg` per slice avoids Windows' 32,767-character command-line limit on timelines with hundreds of cuts and avoids `amix` volume-halving.)*
3. Allocate a zeroed `float32` NumPy buffer of length `ceil((range_end_sec - range_start_sec) * 16000)`.
4. Read each `slice_i.wav`, mix (`+=`) at sample offset `round((timeline_start_sec - range_start_sec) * 16000)`, clip to `[-1.0, 1.0]` (or peak-normalize gently only if clipping occurs), convert to `int16`, and write `timeline_16k.wav`.
5. Clean up all `slice_*.wav` files immediately; delete `timeline_16k.wav` inside a `finally:` block once transcription completes or fails.

---

## 6. Transcription Engines, VAD Chunking & Script Formatter

### 6.1 Unified VAD & Chunking Layer (`vad.py`)
Using **Silero VAD (ONNX)** (~2 MB, fast CPU execution, zero PyTorch dependency required):
* **For Local Engines (`local_whisper.py` and `local_ctc.py`):**
  * Detect speech intervals with configurable silence padding (`min_silence_duration_ms=350`, `speech_pad_ms=150`).
  * Merge short adjacent bursts and cap max speech chunk duration at **15 seconds** (splitting at quietest energy valley if a speaker talks nonstop >15s).
  * **Why:** Gives `snapwre/hohe-asr-amharic` (CTC) exact utterance boundaries and prevents `b1n1yam/shook-medium-amharic-2k` from hitting Whisper's 30s context limit or hallucinating timestamps.
* **For Online Gemini (`gemini.py`):**
  * If total active audio ≤ 8 minutes: send whole audio (or VAD-trimmed non-silent span map).
  * If > 8 minutes: split at VAD silence boundaries nearest to **7-minute targets** with a **10-second overlap** buffer between chunks. Add each chunk's `offset_sec` to returned relative timestamps and deduplicate overlap-boundary segments.

### 6.2 Engine Implementations (`engines/`)

| Engine File | Target Languages | Hardware Target | Model / SDK | Notes |
| :--- | :--- | :--- | :--- | :--- |
| `local_whisper.py` | Amharic (`am`) | NVIDIA CUDA (`>=6 GB VRAM`) | `b1n1yam/shook-medium-amharic-2k` | Prefer converting/running via **CTranslate2 (`faster-whisper`)** with `float16` (or fallback `transformers` `AutoModelForSpeechSeq2Seq` with `language="am", task="transcribe"`). Runs per VAD chunk. |
| `local_ctc.py` | Amharic (`am`) | CPU (Windows/macOS) or low VRAM (`<6 GB`) | `snapwre/hohe-asr-amharic` | `AutoModelForCTC` + `AutoProcessor` (`wav2vec2-bert`, ~600M params). Single-pass inference per 16 kHz VAD chunk; optional ONNX export investigation in Stage 3 to shrink bundle size. |
| `gemini.py` | Amharic (`am`), Tigrinya (`ti`), Afaan Oromoo (`om`), Auto (`auto`) | Online (User BYOK) | `google-genai` (`gemini-3.5-flash-lite`) | Uploads audio chunk via `client.files.upload()`, enforces Pydantic `response_schema`, deletes remote uploaded file via `client.files.delete()` in `finally:` for privacy. |

#### Gemini Prompt & Schema Rules (`gemini.py`)
* **Structured Output Schema:** `segments: list[{ start_sec: float, end_sec: float, text: str }]`, `detected_language: Literal["am", "ti", "om", "mixed"]`.
* **Language Directives:**
  * `am` (Amharic): Strict Unicode **Ge'ez / Fidäl** script (`ሀ–ፖ`), native Ethiopic punctuation (`።`, `፣`, `፤`) where natural.
  * `ti` (Tigrinya): Strict Unicode **Fidäl** script using Tigrinya-specific characters accurately (e.g., `ቐ/ቘ`, `ኸ`, `ቨ`, preserving Tigrinya vocabulary rather than drifting into Amharic).
  * `om` (Afaan Oromoo): Standard **Qubee** Latin orthography preserving long vowels (`aa`, `ee`, `ii`, `oo`, `uu`), geminated consonants (`bb`, `dd`, `tt`), digraphs (`ch`, `dh`, `ny`, `ph`, `sh`), and glottal stops (`'`).
  * **English Loanword Toggle (Default: ON for Gemini):**
    * *ON (Default):* Keep technical/English code-switched terms in Latin script (e.g., `"Adobe Premiere"`, `"AI"`, `"podcast"`) instead of phonetic Fidäl transliteration.
    * *OFF:* Transliterate phonetic borrowings naturally or keep strictly in target script when standard.

### 6.3 Script-Aware Formatter & Subtitle Hygiene (`formatter.py`)
1. **Unicode Normalization:** Apply `unicodedata.normalize("NFC", text)` and strip zero-width garbage characters.
2. **Ethiopic Punctuation Mode (Default: Minimal Modern):**
   * By default, keep mid-sentence punctuation (`፣`, `?`, `!`) and strip trailing `።` at the end of single-sentence caption blocks for clean broadcast/social readability (toggleable to preserve trailing `።`).
3. **Line Wrapping Rules:**
   * **Ethiopic (`am`, `ti`):** Target **32–38 characters per line** (max 2 lines per cue). Prefer breaking after Ethiopic punctuation (`።`, `፣`, `፤`, `፡`) or spaces (` `). Never split mid-word unless a single token exceeds max CPL.
   * **Qubee (`om`):** Target **40–45 characters per line** (max 2 lines per cue). Break strictly at whitespace; never split digraphs (`ch`, `dh`, `ny`, `ph`, `sh`) or apostrophe words (`bu'aa`, `har'a`).
3. **Timing Hygiene:**
   * Split segments exceeding ~6.5s or >2 wrapped lines proportionally by character count across sub-cues.
   * Enforce minimum cue duration (`>= 0.9s` when space permits) and snap overlapping boundaries (`cue[i].end <= cue[i+1].start - 0.04`).
4. **Output Writers:**
   * `.srt` written with **`encoding="utf-8-sig"`** (UTF-8 with BOM) so Premiere Pro never scrambles Ethiopic glyphs on Windows or macOS.
   * `.vtt` (standard UTF-8 WebVTT) and `.json` (`TranscriptDocument` schema).

---

## 7. Premiere Pro CEP Panel & ExtendScript Details (`plugins/premiere-cep/`)

### 7.1 `CSXS/manifest.xml` & Frontend Stack
* **Frontend Tech:** Vanilla HTML/CSS/ES6 JS modules (zero frontend build step, fast iteration inside CEP DevTools).
* **Host Target:** `<Host Name="PPRO" Version="[23.0,99.9]" />` covering Premiere Pro 2023 through 2026+.
* **Runtime:** `<RequiredRuntime Name="CSXS" Version="11.0" />` tested on both Premiere 2023 (`CSXS 11`) and Premiere 2026 (`CSXS 12`), splitting into dual manifests only if 2026 rejects `11.0`.
* **Node.js Flags:** `<Parameter>--enable-nodejs</Parameter>` and `<Parameter>--mixed-context</Parameter>` so `client/js/backend_mgr.js` can call `child_process.spawn` cleanly.

### 7.2 Panel UI Workflow (`client/`)
1. **Header Bar:** Connection dot (Backend running + GPU/CPU badge), Settings gear (Gemini API Key + Local Model Download Manager + Default CPL/Loanword preferences).
2. **Source & Engine Controls:**
   * Language dropdown: `Amharic (አማርኛ)`, `Tigrinya (ትግርኛ)`, `Afaan Oromoo`, `Auto-Detect`.
   * Engine toggle: `Local Offline (Amharic)` vs. `Online Gemini (BYOK)`. Selecting `Tigrinya`, `Afaan Oromoo`, or `Auto-Detect` while on `Local` displays a clear inline prompt to switch to `Online Gemini`.
   * Range radio: `In/Out Points` | `Entire Sequence`.
   * Audio Track dropdown: `All Unmuted Tracks` | `A1` | `A2` | ... | `Selected Clip(s)` (populated dynamically via `premiere.jsx`).
3. **Preflight Feedback Area:**
   * Shows **Hard Blockers** (red card with exact clip/track/timecode + *"Or Transcribe External Audio File..."* button) OR **Warnings** (yellow card with *"Continue Anyway"* button).
4. **Editable Caption Table:**
   * Clicking a cue's timestamp seeks Premiere’s playhead (`seq.setPlayerPosition(ticks)`) so the editor can verify audio in real time.
   * Inline text editing, split cue, merge with next cue, and delete cue buttons.
   * Explicit visual warning if Ethiopic script is selected and **Noto Sans Ethiopic** isn't applied automatically by Premiere: reminds editor to pick `Noto Sans Ethiopic` in Essential Graphics / Captions track style.
5. **Primary Action (`Add to Timeline`):**
   * Calls `POST /export` to persist edited `.srt` + `.json`, then calls `premiere.jsx`'s `importSrtToTrack(srtPath, rangeStartSec)`.

### 7.3 ExtendScript `importSrtToTrack(srtPath, startTimeSeconds)`
* Ensures/creates a dedicated bin named `EthioCaptions` in `app.project.rootItem` (prevents root-bin clutter).
* Re-exports use versioned `.srt` filenames (`<SequenceName>_<lang>_v1.srt`, `v2.srt`, ...) because ExtendScript cannot delete existing caption tracks; the panel displays a quick toast (*"New caption track added—delete the older track if replacing"*).
* Imports the `.srt` into the `EthioCaptions` bin via `app.project.importFiles([srtPath], true, ethioBin, false)`.
* Resolves the imported `ProjectItem`, constructs `var startTime = new Time(); startTime.seconds = startTimeSeconds;`, and invokes `activeSequence.createCaptionTrack(srtItem, startTime)`.
* A bundled `EthioCaptions_NotoSansEthiopic.prtextstyle` installed into Adobe's `Text Styles` directory lets editors apply `Noto Sans Ethiopic` in one click.

---

## 8. Packaging, Model Distribution & Installers

### 8.1 Backend Binary Strategy (Solving PyTorch Bloat)
Shipping raw `torch` + CUDA + `transformers` inside a one-file PyInstaller executable inflates installers to **3–5 GB** and slows cold starts. To keep the installer lean and reliable:
1. **Separate Weights from Executable & Pre-Converted Hosting:** Never bundle Hugging Face weights inside the installer. Download models on-demand into `<AppData>/EthioCaptions/models/` with a resumable progress bar in the panel. If Phase 0 confirms `shook-medium-amharic-2k` converts cleanly to CTranslate2 and `hohe-asr-amharic` exports to ONNX, host pre-converted weights on Hugging Face (with full attribution to `b1n1yam` and `snapwre` under CC-BY-4.0) so end users never need PyTorch just for conversion.
2. **Primary Track (Lean PyTorch-Free Runtime — Spike in Phase 0):**
   * Use **CTranslate2 (`faster-whisper`)** for `shook-medium-amharic-2k` + **ONNX Runtime** for Silero VAD and `hohe-asr-amharic`. If all models run PyTorch-free, package via PyInstaller + static `ffmpeg`/`ffprobe` (~150–250 MB total).
3. **Fallback Track (`uv`-Managed Python 3.12 Venv):**
   * If `hohe-asr-amharic` does not export cleanly to ONNX in Phase 0, ship a lightweight CEP + installer that bootstraps an isolated `uv` Python 3.12 environment into `<AppData>/EthioCaptions/venv/`, auto-selecting CUDA wheels only if an NVIDIA GPU is present (or CPU/Apple Silicon wheels otherwise).

### 8.2 Bundled Fonts, Text Styles & OS Installers (`installers/`)
* **`assets/fonts/` & `assets/styles/`:** Bundles `NotoSansEthiopic-Regular.ttf`, `NotoSansEthiopic-Bold.ttf`, `NotoSans-Regular.ttf` (SIL OFL), and `EthioCaptions_NotoSansEthiopic.prtextstyle`.
* **`install_windows.bat`:**
  1. Sets `PlayerDebugMode = 1` (`REG_SZ`) under `HKCU\Software\Adobe\CSXS.11`, `CSXS.12`, and `CSXS.13`.
  2. Installs bundled fonts into Windows Fonts / user font registry and copies `EthioCaptions_NotoSansEthiopic.prtextstyle` into `%USERPROFILE%\Documents\Adobe\Common\Assets\Text Styles\`.
  3. Copies `premiere-cep/` + packaged backend binary + `ffmpeg`/`ffprobe` into `%APPDATA%\Adobe\CEP\extensions\EthioCaptions\`.
* **`install_mac.command`:**
  1. Runs `defaults write` for `PlayerDebugMode 1` across `com.adobe.CSXS.11`, `.12`, and `.13`, followed by `killall cfprefsd`.
  2. Copies `.ttf` fonts to `~/Library/Fonts/` and `.prtextstyle` to `~/Documents/Adobe/Common/Assets/Text Styles/`.
  3. Copies extension + universal/arm64 backend binary + `ffmpeg` to `~/Library/Application Support/Adobe/CEP/extensions/EthioCaptions/` and strips quarantine (`xattr -dr com.apple.quarantine`).

---

## 9. Step-by-Step Build Plan (Start to Finish)

### Phase 0: Environment & Model Feasibility Spike
* **Tasks:**
  1. Create `.gitignore`, move the 3 user-supplied `.mp4` test clips into git-ignored `samples/`, and extract 16 kHz mono WAV fixtures via `ffmpeg`.
  2. Scaffold `backend/` pinned to **Python 3.12** via `uv` (`pyproject.toml`, `.python-version`, `ruff`, `pytest`).
  3. Run `backend/scripts/phase0_spike.py` to benchmark Silero VAD ONNX, `b1n1yam/shook-medium-amharic-2k` (including `ct2-transformers-converter` + `faster-whisper` GPU/word-timestamp check), and `snapwre/hohe-asr-amharic` (CPU CTC + ONNX export feasibility) on `samples/amharic_16k.wav`.
  4. Verify `gemini-3.5-flash-lite` structured output quality on Amharic, Tigrinya, and Afaan Oromoo sample clips when a test `GEMINI_API_KEY` is supplied.
* **Exit Criteria:** Confirmed runtime & packaging track (PyTorch-free CT2+ONNX vs. `uv`-venv fallback) and verified 16 kHz test WAV fixtures in `samples/`.

### Phase 1: Core Schemas, FFmpeg Audio Builder & VAD
* **Tasks:**
  1. Implement `schemas.py` (manifests, blockers/warnings, `CaptionSegment`, `TranscriptDocument`).
  2. Implement `audio_builder.py` (`ffprobe` stream validation, `ffmpeg` per-slice extraction, NumPy sample-accurate buffer assembly, temp cleanup).
  3. Implement `vad.py` (Silero VAD ONNX speech boundary detection + local <=15s chunking + online ~7m overlap chunking + chunk-offset stitching).
* **Exit Criteria:** Unit tests pass for multi-cut slice stitching, silence gaps, overlapping tracks, corrupted/missing files, and chunk-offset alignment within ±50ms.

### Phase 2: Transcription Engines & Script Formatter
* **Tasks:**
  1. Implement `engines/base.py` abstract interface.
  2. Implement `engines/gemini.py` (`google-genai`, `files.upload`, Pydantic `response_schema`, chunk stitching, loanword prompt toggle, guaranteed `files.delete`).
  3. Implement `engines/local_whisper.py` and `engines/local_ctc.py` integrated with `vad.py`.
  4. Implement `formatter.py` (Ethiopic 32–38 CPL wrapper breaking at `።`, `፣`, `፤`, spaces; Qubee 40–45 CPL wrapper preserving digraphs/apostrophes; subtitle timing hygiene; `utf-8-sig` `.srt`, `.vtt`, `.json`).
* **Exit Criteria:** Unit tests verify Fidäl/Qubee line wrapping edge cases, BOM byte header (`\xef\xbb\xbf`) on `.srt`, and end-to-end transcription on sample clips.

### Phase 3: FastAPI Server, Hardware Detector & Model Manager
* **Tasks:**
  1. Implement `config.py` (`platformdirs`, JSON config/API key persistence, parent-PID watchdog).
  2. Implement `hardware.py` (CUDA VRAM / Apple Silicon / CPU detection & engine auto-recommendation).
  3. Implement `model_manager.py` (resumable Hugging Face model download + SSE progress stream).
  4. Wire `main.py` endpoints (`/health`, `/hardware`, `/settings`, `/models`, `/transcribe`, `/jobs/{id}/events`, `/export`).
* **Exit Criteria:** Full backend integration test passes via FastAPI `TestClient` (health check, mock/real job lifecycle, SSE streaming, `.srt`/`.json` output).

### Phase 4: Premiere Pro CEP Panel & ExtendScript Bridge
* **Tasks:**
  1. Configure `CSXS/manifest.xml` (`PPRO`, `--enable-nodejs`, panel dimensions).
  2. Write `host/premiere.jsx`:
     * `getSequenceTracks()` (lists available tracks & selection state).
     * `inspectTimelineAudio(options)` (extracts clip manifest + detects all 6 Hard Blockers and 4 Warnings).
     * `seekPlayhead(seconds)` (for reviewing cues in the panel).
     * `importSrtToTrack(srtPath, startSec)` (`EthioCaptions` bin + `createCaptionTrack`).
  3. Build `client/` UI (`backend_mgr.js`, `preflight_ui.js`, `editor_ui.js`, `main.js`).
* **Exit Criteria:** End-to-end manual run inside Adobe Premiere Pro on Windows and macOS: In/Out range transcription, blocker trigger on nested sequence, warning override, inline edit, playhead sync, and caption track placement at In-Point.

### Phase 5: Packaging, Installers & QA
* **Tasks:**
  1. Bundle static `ffmpeg`/`ffprobe` + compiled/bootstrapped `backend/` via `installers/build_backend.py`.
  2. Author and test `installers/install_windows.bat` and `installers/install_mac.command` on clean machines without Python/Git installed.
  3. Run full QA matrix:
     * Amharic local GPU (`shook-medium-amharic-2k`) & local CPU (`hohe-asr-amharic`).
     * Mixed Amharic–English podcast (30+ minutes).
     * Tigrinya & Afaan Oromoo clips (online Gemini + chunk stitching).
     * All 6 Hard Deny cases (nested sequence, multicam, speed ramp, reversed clip, offline media, empty track) + external WAV fallback.
     * Premiere re-import workflow (editing text in panel and re-adding to timeline cleanly).
* **Exit Criteria:** Zero unhandled exceptions across QA matrix; clean install/uninstall verified on Windows 11 and macOS.

### Phase 6: Open-Source Release (v1.0)
* **Tasks:**
  1. Write bilingual English/Amharic `README.md` (including clear Noto Sans Ethiopic track-font instructions and Google AI Studio BYOK setup steps).
  2. Record short workflow GIF/demo video.
  3. Publish MIT repo + GitHub Releases (`EthioCaptions-v1.0-Windows.zip`, `EthioCaptions-v1.0-macOS.zip`).

---

## 10. Post-v1.0 Expansion Roadmap (Reusing `backend/` Untouched)

| Version | Target NLE | Adapter Mechanism | Key Additions |
| :--- | :--- | :--- | :--- |
| **v1.1** | **Adobe After Effects** | `plugins/after-effects-cep/` (`AEFT` in `manifest.xml` + `aftereffects.jsx`) | Inspects AVLayer footage paths/in/out for `ffmpeg` extraction; reads `TranscriptDocument.json` to generate timed `TextLayer`s (or `Source Text` keyframes) with `Noto Sans Ethiopic` auto-applied. |
| **v1.2** | **DaVinci Resolve** | `plugins/davinci-resolve/` (`DaVinciResolveScript` Python UI) | Calls `http://127.0.0.1:<port>` directly from Resolve's Python environment and imports `.srt` onto timeline subtitle track. |
| **v1.3** | **CapCut Desktop + Offline `ti`/`om`** | `plugins/capcut-bridge/` + `engines/local_mms.py` | Generates `.srt` / `draft_content.json` caption tracks for CapCut; adds optional downloadable Meta MMS (`tir` / `orm`) weights for fully offline Tigrinya & Afaan Oromoo. |
