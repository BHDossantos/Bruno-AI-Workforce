"""B-roll: turn a still into a slow push-in clip, or fit a video clip to a scene. CPU only."""
import random
from pathlib import Path

from .util import FPS, H, W, duration, run


def still_clip(image: Path, seconds: float, out: Path, seed: int = 0) -> Path:
    """Ken Burns: gentle 6-8% zoom toward a random third of the frame. Upscale first so zoompan doesn't jitter."""
    rnd = random.Random(seed)
    frames = max(1, round(seconds * FPS))
    zmax = 1.06 + rnd.random() * 0.02
    x = rnd.choice(["iw/2-(iw/zoom/2)", "iw/3-(iw/zoom/3)", "2*iw/3-(iw/zoom*2/3)"])
    vf = (f"scale={W*2}:{H*2}:force_original_aspect_ratio=increase,crop={W*2}:{H*2},"
          f"zoompan=z='1+({zmax}-1)*on/{frames}':x='{x}':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS},"
          f"format=yuv420p")
    run(["ffmpeg", "-y", "-v", "error", "-loop", 1, "-i", image, "-vf", vf, "-frames:v", frames,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", 18, "-an", out])
    return Path(out)


def video_clip(src: Path, seconds: float, out: Path, start: float = 0.0, *, pad: bool = True) -> Path:
    """Crop/scale a clip to 9:16, take `seconds` from `start` (looping if too short), drop its audio."""
    src_d = duration(src)
    loop = ["-stream_loop", -1] if pad and src_d - start < seconds else []
    vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS},format=yuv420p"
    run(["ffmpeg", "-y", "-v", "error", *loop, "-ss", start, "-i", src, "-map", "0:V:0", "-t", seconds, "-vf", vf,
         "-c:v", "libx264", "-preset", "veryfast", "-crf", 18, "-an", out])
    return Path(out)


def color_card(seconds: float, out: Path, color: str = "0x111111", image: Path | None = None) -> Path:
    """End-card background: brand colour, or a darkened, blurred still."""
    frames = round(seconds * FPS)
    if image:
        vf = (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
              f"gblur=sigma=30,eq=brightness=-0.25,fps={FPS},format=yuv420p")
        run(["ffmpeg", "-y", "-v", "error", "-loop", 1, "-i", image, "-vf", vf, "-frames:v", frames,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", 18, "-an", out])
    else:
        run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={color}:s={W}x{H}:r={FPS}",
             "-frames:v", frames, "-c:v", "libx264", "-preset", "veryfast", "-crf", 18, "-pix_fmt", "yuv420p", out])
    return Path(out)
