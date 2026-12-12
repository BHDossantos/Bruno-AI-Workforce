"""Use the original sound from an on-camera presenter clip, not a dubbed voice."""
import json
import math
from pathlib import Path

from .util import SR, run


def _number(raw):
    try:
        number = float(raw)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def extract_recorded_audio(video, out_wav, *, start=0.0, seconds=None) -> tuple[Path, float]:
    """Write mono PCM from the same source window used to crop the presenter picture."""
    start = _number(start)
    length = _number(seconds)
    if start is None or start < 0:
        raise ValueError("Recorded presenter start must be a finite nonnegative time.")
    if seconds is not None and (length is None or length <= 0):
        raise ValueError("Recorded presenter seconds must be a finite positive duration.")

    video, out_wav = Path(video), Path(out_wav)
    if not video.is_file():
        raise ValueError(f"Recorded presenter video is missing: {video}")
    if video.resolve() == out_wav.resolve():
        raise ValueError("Recorded presenter audio output must not overwrite the video.")
    try:
        info = json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                               "stream=codec_type,start_time,duration:stream_disposition=attached_pic:stream_tags=DURATION:"
                               "format=start_time,duration", "-of", "json", video]).stdout)
    except (RuntimeError, ValueError) as exc:
        raise ValueError(f"Recorded presenter clip could not be read: {video}") from exc

    tracks = info.get("streams", [])
    picture = next((s for s in tracks if s.get("codec_type") == "video"
                    and not s.get("disposition", {}).get("attached_pic")), None)
    if picture is None:
        raise ValueError("Recorded presenter clip needs an actual video track.")
    sound = next((s for s in tracks if s.get("codec_type") == "audio"), None)
    if sound is None:
        raise ValueError("Recorded presenter clip has no audio track. Use a recording with sound.")

    fmt = info.get("format", {})
    origin = _number(fmt.get("start_time")) or 0.0

    def bounds(stream):
        first = _number(stream.get("start_time"))
        first = first - origin if first is not None else 0.0
        duration = _number(stream.get("duration"))
        if duration is not None:
            return first, first + duration
        # Matroska often carries track end time as a tag instead of stream.duration.
        stamp = stream.get("tags", {}).get("DURATION", "").split(":")
        if len(stamp) == 3 and all(_number(component) is not None for component in stamp):
            hours, minutes, seconds = map(float, stamp)
            return first, 3600 * hours + 60 * minutes + seconds - origin
        return first, _number(fmt.get("duration"))

    pic_first, pic_end = bounds(picture)
    if pic_end is None or pic_end <= 0:
        raise ValueError("Recorded presenter video duration could not be determined.")
    if start < pic_first - .001 or start >= pic_end:
        raise ValueError("Recorded presenter start is outside the video track.")
    end = pic_end if length is None else start + length
    if end > pic_end + .001:
        raise ValueError("Recorded presenter segment extends past the end of the video track.")
    length = min(end, pic_end) - start
    aud_first, aud_end = bounds(sound)
    if start + length <= aud_first or (aud_end is not None and start >= aud_end):
        raise ValueError("Recorded presenter segment has no source audio in that time range.")

    # Accurate input seeking preserves stream offsets relative to the same trim used for video.
    # Fill timestamp gaps and pad only a short source stream; never substitute generated speech.
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.9f}", "-i", video,
         "-map", "0:a:0", "-vn", "-af", f"aresample={SR}:async=1:first_pts=0,apad",
         "-t", f"{length:.9f}", "-ar", SR, "-ac", "1", "-c:a", "pcm_s16le", out_wav])
    return out_wav, length
