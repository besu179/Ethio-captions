"""Script-aware subtitle formatter (Ethiopic & Qubee), timing hygiene, and SRT/VTT/JSON writers."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from app.schemas import CaptionSegment, TranscriptDocument, WordTiming

ETHIOPIC_LANGS = {"am", "ti"}
DEFAULT_ETHIOPIC_CPL = 36
DEFAULT_QUBEE_CPL = 42
_ETHIOPIC_BREAK_CHARS = ("።", "፣", "፤", "፡")
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")
_LANG_TAG_RE = re.compile(r"(?:^|\s)\[[A-Z]{2,5}\]\s*")
_MULTISPACE_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Apply NFC normalization, strip invisible chars & CTC language tags like [AMH]."""
    cleaned = unicodedata.normalize("NFC", text)
    cleaned = _ZERO_WIDTH_RE.sub("", cleaned)
    cleaned = _LANG_TAG_RE.sub(" ", cleaned)
    cleaned = _MULTISPACE_RE.sub(" ", cleaned).strip()
    return cleaned


def apply_ethiopic_punctuation(
    text: str,
    *,
    strip_trailing_period: bool = True,
) -> str:
    """Strip trailing Ethiopic full stop (።) while preserving mid-sentence marks."""
    if not strip_trailing_period:
        return text
    return re.sub(r"።+\s*$", "", text).strip()


def target_cpl_for_language(language: str, cpl_override: int | None = None) -> int:
    """Return max characters per line for the target script/language."""
    if cpl_override is not None:
        return cpl_override
    return DEFAULT_ETHIOPIC_CPL if language in ETHIOPIC_LANGS else DEFAULT_QUBEE_CPL


def _tokenize_for_wrap(text: str, language: str) -> list[str]:
    """Split text into unbreakable tokens (preserving Qubee digraphs/apostrophes)."""
    if language in ETHIOPIC_LANGS:
        # Insert break opportunity right after Ethiopic punctuation marks like ።፣፤፡
        spaced = re.sub(r"([።፣፤፡])(?=\S)", r"\1 ", text)
        return [tok for tok in spaced.split(" ") if tok]
    # For Qubee (and Latin/auto), break strictly at whitespace so digraphs & apostrophes stay intact
    return [tok for tok in text.split(" ") if tok]


def _wrap_tokens(tokens: list[str], max_cpl: int) -> list[str]:
    """Greedy balanced-friendly line wrapper preserving word/punctuation integrity."""
    if not tokens:
        return []

    lines: list[str] = []
    current = tokens[0]
    for tok in tokens[1:]:
        candidate = f"{current} {tok}"
        if len(candidate) <= max_cpl:
            current = candidate
        else:
            lines.append(current)
            current = tok
    lines.append(current)
    return lines


def _rebalance_two_lines(tokens: list[str], max_cpl: int) -> list[str]:
    """When text fits in 2 lines, prefer splitting near the midpoint or Ethiopic punctuation."""
    full = " ".join(tokens)
    if len(full) <= max_cpl or len(tokens) < 2:
        return [full] if full else []

    best_idx: int | None = None
    best_score = float("inf")
    for split_idx in range(1, len(tokens)):
        left = " ".join(tokens[:split_idx])
        right = " ".join(tokens[split_idx:])
        if len(left) <= max_cpl and len(right) <= max_cpl:
            diff = abs(len(left) - len(right))
            # Strongly prefer breaking right after Ethiopic punctuation when both lines are readable
            bonus = (
                -22
                if tokens[split_idx - 1].endswith(_ETHIOPIC_BREAK_CHARS) and len(left) >= 8
                else 0
            )
            score = diff + bonus
            if score < best_score:
                best_score = score
                best_idx = split_idx

    if best_idx is not None:
        return [" ".join(tokens[:best_idx]), " ".join(tokens[best_idx:])]
    return _wrap_tokens(tokens, max_cpl)


def wrap_lines(
    text: str,
    language: str,
    *,
    cpl_override: int | None = None,
) -> list[str]:
    """Wrap subtitle text cleanly for Ethiopic (32-38 CPL) or Qubee (40-45 CPL)."""
    cleaned = normalize_text(text)
    if not cleaned:
        return []
    max_cpl = target_cpl_for_language(language, cpl_override)
    tokens = _tokenize_for_wrap(cleaned, language)
    if len(" ".join(tokens)) <= max_cpl * 2:
        return _rebalance_two_lines(tokens, max_cpl)
    return _wrap_tokens(tokens, max_cpl)


def _split_long_segment(
    seg: CaptionSegment,
    language: str,
    *,
    max_cpl: int,
    max_lines: int,
    max_duration_s: float,
) -> list[CaptionSegment]:
    """Split cues exceeding max_lines or max_duration_s proportionally across sub-cues."""
    tokens = _tokenize_for_wrap(seg.text, language)
    wrapped = _wrap_tokens(tokens, max_cpl)
    duration = seg.end - seg.start
    needs_split = len(wrapped) > max_lines or (duration > max_duration_s and len(tokens) >= 2)
    if not needs_split:
        return [seg]

    num_parts_by_lines = max(1, (len(wrapped) + max_lines - 1) // max_lines)
    extra_part = 1 if duration % max_duration_s > 0.01 else 0
    num_parts_by_dur = max(1, int(duration // max_duration_s) + extra_part)
    num_parts = min(len(tokens), max(num_parts_by_lines, num_parts_by_dur))
    if num_parts <= 1:
        return [seg]

    # Partition tokens greedily by character count target
    total_chars = sum(len(t) for t in tokens)
    target_chars = total_chars / float(num_parts)
    groups: list[list[str]] = []
    current: list[str] = []
    acc = 0
    for idx, tok in enumerate(tokens):
        current.append(tok)
        acc += len(tok)
        remaining_tokens = len(tokens) - idx - 1
        remaining_parts = num_parts - len(groups) - 1
        if remaining_parts > 0 and (acc >= target_chars or remaining_tokens <= remaining_parts):
            groups.append(current)
            current = []
            acc = 0
    if current:
        groups.append(current)

    # Map optional word timings sequentially across token groups
    word_cursor = 0
    out: list[CaptionSegment] = []
    time_cursor = seg.start
    char_sum = max(1, sum(len(" ".join(g)) for g in groups))
    for g_idx, group in enumerate(groups):
        g_text = " ".join(group)
        if g_idx == len(groups) - 1:
            g_end = seg.end
        else:
            share = len(g_text) / float(char_sum)
            g_end = round(time_cursor + duration * share, 3)

        g_words: list[WordTiming] = []
        if seg.words:
            take = len(group)
            g_words = seg.words[word_cursor : word_cursor + take]
            word_cursor += take
            if g_words:
                time_start = g_words[0].start
                time_end = max(time_start, g_words[-1].end)
                out.append(
                    CaptionSegment(
                        id=1,
                        start=time_start,
                        end=time_end,
                        text=g_text,
                        confidence=seg.confidence,
                        words=g_words,
                    )
                )
                time_cursor = time_end
                continue

        out.append(
            CaptionSegment(
                id=1,
                start=round(time_cursor, 3),
                end=max(round(time_cursor, 3), round(g_end, 3)),
                text=g_text,
                confidence=seg.confidence,
                words=[],
            )
        )
        time_cursor = g_end
    return out


def format_segments(
    segments: list[CaptionSegment],
    language: str,
    *,
    strip_trailing_ethiopic_period: bool = True,
    cpl_override: int | None = None,
    max_lines: int = 2,
    max_duration_s: float = 6.5,
    min_duration_s: float = 0.9,
    min_gap_s: float = 0.04,
) -> list[CaptionSegment]:
    """Normalize, wrap, split long cues, and enforce clean subtitle timing hygiene."""
    max_cpl = target_cpl_for_language(language, cpl_override)
    expanded: list[CaptionSegment] = []

    for seg in segments:
        cleaned = normalize_text(seg.text)
        if not cleaned:
            continue
        base_seg = CaptionSegment(
            id=1,
            start=max(0.0, seg.start),
            end=max(max(0.0, seg.start), seg.end),
            text=cleaned,
            confidence=seg.confidence,
            words=list(seg.words),
        )
        expanded.extend(
            _split_long_segment(
                base_seg,
                language,
                max_cpl=max_cpl,
                max_lines=max_lines,
                max_duration_s=max_duration_s,
            )
        )

    formatted: list[CaptionSegment] = []
    for idx, seg in enumerate(expanded):
        text = seg.text
        if language in ETHIOPIC_LANGS:
            text = apply_ethiopic_punctuation(
                text, strip_trailing_period=strip_trailing_ethiopic_period
            )
        lines = wrap_lines(text, language, cpl_override=max_cpl)
        if not lines:
            continue

        start = round(seg.start, 3)
        end = round(seg.end, 3)
        if formatted and start < formatted[-1].end + min_gap_s:
            start = round(formatted[-1].end + min_gap_s, 3)
        if end < start:
            end = start

        # Gently extend short cues up to min_duration_s if gap to next cue allows
        if end - start < min_duration_s:
            desired_end = round(start + min_duration_s, 3)
            if idx + 1 < len(expanded):
                max_allowed = round(expanded[idx + 1].start - min_gap_s, 3)
                end = max(end, min(desired_end, max_allowed))
            else:
                end = desired_end

        formatted.append(
            CaptionSegment(
                id=len(formatted) + 1,
                start=start,
                end=end,
                text="\n".join(lines).replace("\n", " "),
                lines=lines,
                confidence=seg.confidence,
                words=list(seg.words),
            )
        )
    return formatted


def _format_timestamp(seconds: float, sep: str) -> str:
    ms_total = max(0, round(seconds * 1000))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{sep}{millis:03d}"


def format_srt_timestamp(seconds: float) -> str:
    """Format seconds as SRT timestamp (HH:MM:SS,mmm)."""
    return _format_timestamp(seconds, ",")


def format_vtt_timestamp(seconds: float) -> str:
    """Format seconds as WebVTT timestamp (HH:MM:SS.mmm)."""
    return _format_timestamp(seconds, ".")


def render_srt(segments: list[CaptionSegment]) -> str:
    """Render segments into SRT format text."""
    blocks: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        body = "\n".join(seg.lines) if seg.lines else seg.text
        blocks.append(
            f"{idx}\n{format_srt_timestamp(seg.start)} --> {format_srt_timestamp(seg.end)}\n{body}"
        )
    return ("\n\n".join(blocks) + "\n") if blocks else ""


def render_vtt(segments: list[CaptionSegment]) -> str:
    """Render segments into WebVTT format text."""
    blocks: list[str] = ["WEBVTT"]
    for seg in segments:
        body = "\n".join(seg.lines) if seg.lines else seg.text
        blocks.append(
            f"{format_vtt_timestamp(seg.start)} --> {format_vtt_timestamp(seg.end)}\n{body}"
        )
    return "\n\n".join(blocks) + "\n"


def write_srt(segments: list[CaptionSegment], output_path: str | Path) -> Path:
    """Write SRT with UTF-8 BOM (utf-8-sig) so Premiere Pro preserves Ethiopic glyphs."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_srt(segments), encoding="utf-8-sig", newline="\n")
    return path


def write_vtt(segments: list[CaptionSegment], output_path: str | Path) -> Path:
    """Write standard UTF-8 WebVTT file."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_vtt(segments), encoding="utf-8", newline="\n")
    return path


def write_json(document: TranscriptDocument, output_path: str | Path) -> Path:
    """Write TranscriptDocument JSON preserving Ethiopic/Qubee characters unescaped."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document.model_dump_json(indent=2), encoding="utf-8", newline="\n")
    return path
