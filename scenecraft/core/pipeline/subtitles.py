"""SRT subtitles and plain-text transcript.

Rules: at most 42 characters per line, at most two lines per caption. Timing comes from
faster-whisper word timestamps when available (aligned to the known narration text);
otherwise it is spread over the voice length by character count.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

MAX_CHARS = 42
MAX_LINES = 2
MIN_CAPTION = 0.8   # seconds a caption stays on screen at least
_SENTENCE = re.compile(r"(?<=[.!?…])\s+")
_WORD_TIMES = list[tuple[str, float, float]]


@dataclass
class Caption:
    start: float
    end: float
    lines: list[str]


def wrap_text(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    """Greedy wrap into lines of at most max_chars; over-long words are split."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        while len(word) > max_chars:
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:max_chars])
            word = word[max_chars:]
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= max_chars:
            cur += " " + word
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def split_captions(text: str) -> list[list[str]]:
    """Text -> captions (each a list of 1..MAX_LINES lines). Captions never span sentences."""
    caps: list[list[str]] = []
    for sentence in filter(None, (s.strip() for s in _SENTENCE.split(" ".join(text.split())))):
        lines = wrap_text(sentence)
        for i in range(0, len(lines), MAX_LINES):
            caps.append(lines[i:i + MAX_LINES])
    return caps


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.casefold())


def proportional_times(words: list[str], start: float, duration: float) -> _WORD_TIMES:
    """Spread words over [start, start+duration] weighted by length (fallback timing)."""
    weights = [len(w) + 2 for w in words]
    total = sum(weights) or 1
    t, out = start, []
    for w, wt in zip(words, weights):
        d = duration * wt / total
        out.append((w, t, t + d))
        t += d
    return out


def align_words(words: list[str], heard: _WORD_TIMES, start: float, duration: float) -> _WORD_TIMES:
    """Give every known narration word a time: matched words take the recognised time,
    words in between are interpolated. `heard` times are relative to the audio start."""
    if not heard or not words:
        return proportional_times(words, start, duration)
    a = [_norm(w) for w in words]
    b = [_norm(h[0]) for h in heard]
    times: list[tuple[float, float] | None] = [None] * len(words)
    for blk in difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks():
        for k in range(blk.size):
            times[blk.a + k] = (heard[blk.b + k][1], heard[blk.b + k][2])
    matched = [i for i, t in enumerate(times) if t]
    if len(matched) < max(1, len(words) // 3):  # recognition too poor to trust
        return proportional_times(words, start, duration)
    # interpolate gaps by character weight between known anchors (start of the next matched word)
    anchors = [(-1, 0.0)] + [(i, times[i][0]) for i in matched] + [(len(words), duration)]
    res: list[tuple[float, float]] = [(0.0, 0.0)] * len(words)
    for i in matched:
        res[i] = times[i]
    for (i0, t0), (i1, t1) in zip(anchors, anchors[1:]):
        gap = list(range(i0 + 1, i1))
        if not gap:
            continue
        lo = times[i0][1] if i0 >= 0 and times[i0] else t0
        hi = t1
        wts = [len(words[g]) + 2 for g in gap]
        tot = sum(wts)
        t = lo
        for g, wt in zip(gap, wts):
            d = max(0.0, (hi - lo)) * wt / tot
            res[g] = (t, t + d)
            t += d
    return [(w, start + s, start + max(e, s)) for w, (s, e) in zip(words, res)]


def build_captions(text: str, word_times: _WORD_TIMES, scene_end: float) -> list[Caption]:
    """Attach times to the caption split. word_times are absolute (seconds in the final video)."""
    caps = split_captions(text)
    out: list[Caption] = []
    idx = 0
    for lines in caps:
        n = len(" ".join(lines).split())
        chunk = word_times[idx: idx + n]
        idx += n
        if not chunk:
            continue
        start, end = chunk[0][1], chunk[-1][2]
        out.append(Caption(start, max(end, start + MIN_CAPTION), lines))
    # keep captions inside the scene and non-overlapping
    for i, c in enumerate(out):
        limit = out[i + 1].start if i + 1 < len(out) else scene_end
        c.end = min(c.end, limit, scene_end)
        if c.end <= c.start:
            c.end = min(c.start + 0.2, scene_end)
    return out


def fmt_time(t: float) -> str:
    ms = max(0, round(t * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02}:{m:02}:{s:02},{ms:03}"


def to_srt(captions: list[Caption]) -> str:
    blocks = [f"{i}\n{fmt_time(c.start)} --> {fmt_time(c.end)}\n" + "\n".join(c.lines)
              for i, c in enumerate(captions, 1)]
    return "\n\n".join(blocks) + "\n"


def validate_srt_rules(captions: list[Caption]) -> list[str]:
    """Problems against the product rules (empty list = fine)."""
    bad = []
    for i, c in enumerate(captions, 1):
        if len(c.lines) > MAX_LINES:
            bad.append(f"#{i}: {len(c.lines)} lines")
        for ln in c.lines:
            if len(ln) > MAX_CHARS:
                bad.append(f"#{i}: line of {len(ln)} characters")
    return bad


_MODEL_CACHE: dict[str, object] = {}


def _load_audio(path: Path):
    """16 kHz mono float32 samples decoded with our own ffmpeg (independent of faster-whisper's PyAV)."""
    import subprocess

    import numpy as np

    from scenecraft.core import tools

    raw = subprocess.run(
        [tools.require_tool("ffmpeg"), "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", "16000", "-"],
        capture_output=True, check=True, timeout=120,
    ).stdout
    return np.frombuffer(raw, dtype=np.float32)


def transcribe_words(audio: Path, model_size: str = "small", language: str = "en") -> _WORD_TIMES:
    """Word timings via faster-whisper. Returns [] when it is unavailable or fails (caller falls back)."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return []
    try:
        model = _MODEL_CACHE.get(model_size)
        if model is None:
            model = _MODEL_CACHE[model_size] = WhisperModel(model_size, device="cpu", compute_type="int8")
        segments, _ = model.transcribe(_load_audio(audio), language=language, word_timestamps=True)
        return [(w.word.strip(), float(w.start), float(w.end)) for s in segments for w in (s.words or [])]
    except Exception:  # model download/offline/decoding problems must not break production
        return []


def transcribe_with(whisper, audio: Path, language: str) -> _WORD_TIMES:
    """Call a word-timing function; stand-ins without a `language` parameter are called with the audio only."""
    import inspect

    try:
        takes_language = "language" in inspect.signature(whisper).parameters
    except (TypeError, ValueError):
        takes_language = False
    return whisper(audio, language=language) if takes_language else whisper(audio)


def captions_for_scenes(scenes: list[tuple[str, float, float, Path]], whisper, language: str,
                        use_whisper: bool = True) -> tuple[list[Caption], list[str]]:
    """Captions + transcript paragraphs for a whole video.

    `scenes` is [(narration, scene_duration, voice_seconds, voice_file)] in order. Times are absolute in the final
    video: every scene starts after the previous ones, the voice after the lead-in.
    """
    from scenecraft.core.pipeline import assemble

    captions: list[Caption] = []
    paragraphs: list[str] = []
    offset = 0.0
    for narration, duration, voice_seconds, voice_file in scenes:
        words = narration.split()
        heard = transcribe_with(whisper, voice_file, language) if use_whisper and whisper else []
        timed = align_words(words, heard, offset + assemble.LEAD_IN, voice_seconds)
        captions += build_captions(narration, timed, offset + duration)
        paragraphs.append(narration)
        offset += duration
    return captions, paragraphs


_SRT_BLOCK_TIME = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")


def _secs(h: str, m: str, s: str, ms: str) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000


def parse_srt(text: str) -> list[Caption]:
    """SRT text -> captions (cue numbers are ignored; malformed blocks are skipped)."""
    out: list[Caption] = []
    for block in re.split(r"\n\s*\n", text.replace("\r\n", "\n").strip()):
        lines = [ln for ln in block.split("\n") if ln.strip()]
        for i, ln in enumerate(lines):
            m = _SRT_BLOCK_TIME.search(ln)
            if m:
                body = [x.strip() for x in lines[i + 1:] if x.strip()]
                if body:
                    out.append(Caption(_secs(*m.groups()[:4]), _secs(*m.groups()[4:]), body))
                break
    return out


def shift_captions(captions: list[Caption], offset: float, window: tuple[float, float] | None = None) -> list[Caption]:
    """Move captions by `offset` seconds. With `window` (start, end) keep only what is inside it, cut to it, and
    make the window start the new zero (offset is then added on top)."""
    out: list[Caption] = []
    for c in captions:
        start, end = c.start, c.end
        if window:
            lo, hi = window
            if end <= lo or start >= hi:
                continue
            start, end = max(start, lo) - lo, min(end, hi) - lo
            if end - start < 0.05:
                continue
        out.append(Caption(max(0.0, start + offset), max(0.0, end + offset), list(c.lines)))
    return out


def write_outputs(captions: list[Caption], transcript_paragraphs: list[str], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    srt, txt = out_dir / "subs.srt", out_dir / "transcript.txt"
    srt.write_text(to_srt(captions), encoding="utf-8")
    txt.write_text("\n\n".join(transcript_paragraphs) + "\n", encoding="utf-8")
    return srt, txt
