"""Burned-in captions as an ASS file.

Word timings come from faster-whisper (MIT; Whisper weights MIT) when it is installed and its
model is reachable. Otherwise words are spread over each scene's speech by character length,
which is close enough for 2-3 word caption chunks because we know each scene's exact span.
"""
import logging
import subprocess
from pathlib import Path

STYLE = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter,74,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,5,2,2,80,80,520,1
Style: Label,Inter,34,&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,0,0,0,0,100,100,0,0,3,0,0,9,40,40,60,1
Style: Card,Inter,84,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,4,0,5,80,80,0,1
Style: CardSub,Inter,52,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,3,0,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _t(s: float) -> str:
    s = max(0.0, s)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{sec:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def word_times(text: str, start: float, end: float):
    """Spread words over [start, end] by character length."""
    words = text.split()
    total = sum(len(w) + 1 for w in words) or 1
    t, out = start, []
    for w in words:
        d = (end - start) * (len(w) + 1) / total
        out.append((w, t, t + d))
        t += d
    return out


def whisper_words(wav: Path, lang: str):
    try:
        from .util import configure_model_cache, has_gpu
        configure_model_cache()
        import numpy as np
        from faster_whisper import WhisperModel
        model = WhisperModel("small", device="cuda" if has_gpu() else "cpu",
                             compute_type="float16" if has_gpu() else "int8")
        # Pass PCM rather than a path: this avoids PyAV decoder API version mismatches.
        pcm = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(wav), "-vn",
                                       "-ac", "1", "-ar", "16000", "-f", "f32le", "-"])
        segs, _ = model.transcribe(np.frombuffer(pcm, dtype=np.float32), language=lang, word_timestamps=True)
        return [(w.word.strip(), w.start, w.end) for s in segs for w in s.words]
    except Exception as exc:
        logging.getLogger(__name__).warning("Actual caption timing unavailable (%s); using script timing", type(exc).__name__)
        return None


def chunk(words, max_words=3, max_chars=18):
    """Group words into short on-screen chunks, breaking after punctuation."""
    out, cur = [], []
    for w in words:
        cur.append(w)
        text = " ".join(x[0] for x in cur)
        if len(cur) >= max_words or len(text) >= max_chars or w[0][-1:] in ".,!?;:":
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return [(" ".join(x[0] for x in c), c[0][1], c[-1][2]) for c in out]


def build_ass(path: Path, words, total: float, label: str | None,
              card: tuple[str, str] | None, card_start: float):
    lines = [STYLE]
    chunks = chunk(words)
    for i, (text, s, e) in enumerate(chunks):
        # hold each chunk until the next one starts (no flicker), capped at 1.2 s past its last word
        nxt = chunks[i + 1][1] if i + 1 < len(chunks) else e + 0.4
        lines.append(f"Dialogue: 0,{_t(s)},{_t(min(nxt, e + 1.2))},Cap,,0,0,0,,{_esc(text)}")
    if label:
        lines.append(f"Dialogue: 1,{_t(0)},{_t(total)},Label,,0,0,0,,{_esc(label)}")
    if card:
        title, sub = card
        lines.append(f"Dialogue: 2,{_t(card_start)},{_t(total)},Card,,0,0,0,,{{\\fad(250,0)\\pos(540,880)}}{_esc(title)}")
        if sub:
            lines.append(f"Dialogue: 2,{_t(card_start + 0.15)},{_t(total)},CardSub,,0,0,0,,{{\\fad(250,0)\\pos(540,1010)}}{_esc(sub)}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Path(path)
