# EthioCaptions v1.0 — QA Matrix

Complete these checks across **Adobe Premiere Pro 2023 (`CSXS 11`)** and **Premiere Pro 2026 (`CSXS 12`)** before tagging `v1.0.0`.

## 1. Installation & Startup
- [ ] Run `install_windows.bat` on a clean account/machine (no admin UAC prompt for fonts/extension).
- [ ] Confirm `Window → Extensions → EthioCaptions` loads cleanly in **Premiere Pro 2023**.
- [ ] Confirm `Window → Extensions → EthioCaptions` loads cleanly in **Premiere Pro 2026** (if 2026 rejects `CSXS 11.0`, split a `CSXS 12.0` manifest).
- [ ] Confirm status dot turns green (`Ready`) and hardware badge matches (`CUDA • XGB` or `CPU`).
- [ ] Confirm closing the panel cleanly terminates the background Python backend (no orphan process).

## 2. Transcription Matrix
- [ ] **Amharic short** (`amharic test.mp4`) — Local GPU (`local_whisper`) & Local CPU (`local_ctc`).
- [ ] **Amharic long** (`amharic_long.MP3`, 19.5 min) — Local GPU & Local CPU; verify no `[AMH]` prefix tags and alignment matches clip end.
- [ ] **Tigrinya short & long** — Online Gemini (`gemini-3.5-flash-lite`); verify Fidäl Tigrinya chars and timestamp bounds `<= clip duration`.
- [ ] **Afaan Oromoo short & long** — Online Gemini; verify Qubee spelling (long vowels, digraphs, apostrophes) and timestamp bounds `<= clip duration`.
- [ ] **Range: In / Out Points** — captions placed cleanly starting at the sequence In-Point (not `00:00:00`).

## 3. Preflight Guardrails & Error UX
- [ ] Empty sequence / muted track → plain-English `No Active Audio Found` blocker + external WAV/MP3 fallback.
- [ ] Nested sequence → `Nested Sequence Detected` blocker + `Jump to <tc>` seeks playhead.
- [ ] Multicam clip → `Multicam Clip Detected` blocker.
- [ ] Speed-modified (`1.5x`) or reversed clip → `Speed Change Detected` / `Reversed Audio Detected` blocker.
- [ ] Offline/missing file → `Offline or Synthetic Media` blocker.
- [ ] Overlapping tracks (dialogue + music) → yellow `Heads up` warning + `Continue Anyway`.
- [ ] Invalid Gemini API key → persistent red error banner with friendly message, `Copy details`, and `×`.
- [ ] Missing API key / missing local model → upfront check opens Settings (`⚙`) before running preflight.
- [ ] Clicking **Cancel** mid-job stops transcription cleanly and restores buttons.

## 4. Inline Editor & Timeline Import
- [ ] Edit text, start/end time, click `▶` to seek Premiere playhead.
- [ ] Verify CPL pill turns yellow/red when exceeding `36` (Ethiopic) / `42` (Qubee) and `Split` is disabled on 1-word cues.
- [ ] Use **Find & Replace** across multiple cues.
- [ ] Confirm inline `Keep Edits / Replace` bar appears if clicking `Generate Captions` with unsaved edits.
- [ ] Click **Add to Timeline** twice after editing → creates `_v1.srt` then `_v2.srt` in `EthioCaptions` bin next to `.prproj`.
- [ ] Verify UTF-8 BOM `.srt` renders Fidäl cleanly in Premiere when `Noto Sans Ethiopic` is applied.
