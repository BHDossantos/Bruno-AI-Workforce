"""Finish any rendered clip for posting: true 9:16 at 1080x1920, 30 fps, 48 kHz stereo AAC,
loudness -14 LUFS / -1.5 dBTP, H.264 + faststart. Use it on drafts made by another tool
(for example 852x1280 renders with 16 kHz audio) before they go to QA.

A clip that isn't 9:16 is not stretched or cropped into the face: it is scaled to fit and the empty
band is filled with a blurred copy of the same frame. Upsampling 16 kHz audio fixes the format, not
the sound: audio recorded or generated at 16 kHz stays dull, so regenerate the voice at 24 kHz or more.
"""
import json
from pathlib import Path

from .assemble import _loudnorm_args
from .util import FPS, H, SR, W, run


def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,sample_rate,channels",
             "-of", "json", path])
    return json.loads(r.stdout)["streams"]


def finish(src: Path, out: Path) -> dict:
    src, out = Path(src), Path(out)
    streams = probe(src)
    v = next(s for s in streams if s["codec_type"] == "video")
    a = next((s for s in streams if s["codec_type"] == "audio"), None)
    if a is None:
        raise RuntimeError(f"{src.name} has no audio; a silent clip can't pass QA")
    vf = (f"[0:v]split=2[bg][fg];"
          f"[bg]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},gblur=sigma=40,eq=brightness=-0.08[bgb];"
          f"[fg]scale={W}:{H}:force_original_aspect_ratio=decrease[fgs];"
          f"[bgb][fgs]overlay=(W-w)/2:(H-h)/2,fps={FPS},format=yuv420p[v]")
    ln = _loudnorm_args(src, "")
    run(["ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex", vf, "-map", "[v]", "-map", "0:a:0",
         "-af", f"{ln},aresample={SR}", "-ar", SR, "-ac", 2,
         "-c:v", "libx264", "-preset", "medium", "-crf", 19, "-c:a", "aac", "-b:a", "192k",
         "-movflags", "+faststart", out])
    return {"input": f"{v['width']}x{v['height']}, {a.get('sample_rate')} Hz",
            "output": f"{W}x{H}, {SR} Hz stereo, -14 LUFS", "file": str(out),
            "warning": "source audio below 24 kHz: regenerate the voice" if int(a.get("sample_rate", 0)) < 24000 else None}
