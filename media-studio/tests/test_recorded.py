import subprocess
from pathlib import Path
import sys
import wave

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.recorded import extract_recorded_audio  # noqa: E402
from studio.util import SR  # noqa: E402


def ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *map(str, args)], check=True)


def test_recorded_segment_picks_matching_audio(tmp_path):
    clip = tmp_path / "fixture.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=2",
       "-f", "lavfi", "-i", "sine=f=220:d=1",
       "-f", "lavfi", "-i", "sine=f=660:d=1", "-filter_complex",
       "[1:a][2:a]concat=n=2:v=0:a=1[a]", "-map", "0:v", "-map", "[a]",
       "-c:v", "ffv1", "-c:a", "pcm_s16le", clip)
    result, seconds = extract_recorded_audio(clip, tmp_path / "voice.wav", start=1.25, seconds=.5)
    assert seconds == pytest.approx(.5)
    with wave.open(str(result)) as w:
        assert (w.getframerate(), w.getnchannels()) == (SR, 1)
        assert w.getnframes() == int(.5 * SR)
        frames = memoryview(w.readframes(w.getnframes())).cast("h")
    crossings = sum(a <= 0 < b for a, b in zip(frames, frames[1:]))
    assert 323 <= crossings <= 337  # second tone, not first


def test_recorded_rejects_silent_clip_and_bad_ranges(tmp_path):
    quiet = tmp_path / "quiet.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=160x90:d=1", "-c:v", "ffv1", quiet)
    with pytest.raises(ValueError, match="no audio track"):
        extract_recorded_audio(quiet, tmp_path / "none.wav")

    clip = tmp_path / "fixture.mkv"
    ff("-f", "lavfi", "-i", "testsrc2=s=160x90:d=1",
       "-f", "lavfi", "-i", "sine=d=1", "-c:v", "ffv1", "-c:a", "pcm_s16le", clip)
    with pytest.raises(ValueError, match="outside the video"):
        extract_recorded_audio(clip, tmp_path / "none.wav", start=1)
    with pytest.raises(ValueError, match="past the end"):
        extract_recorded_audio(clip, tmp_path / "none.wav", start=.5, seconds=.75)
    with pytest.raises(ValueError, match="finite positive"):
        extract_recorded_audio(clip, tmp_path / "none.wav", seconds=float("nan"))


def test_recorded_preserves_delayed_audio_offset(tmp_path):
    clip = tmp_path / "delayed.mp4"
    ff("-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=3", "-itsoffset", 1,
       "-f", "lavfi", "-i", "sine=f=660:d=2", "-map", "0:v", "-map", "1:a",
       "-c:v", "libx264", "-c:a", "aac", clip)
    wav, _ = extract_recorded_audio(clip, tmp_path / "voice.wav", start=.5, seconds=1.25)
    with wave.open(str(wav)) as w:
        frames = memoryview(w.readframes(w.getnframes())).cast("h")
    assert len(frames) == int(1.25 * SR)
    assert max(abs(frame) for frame in frames[:int(.4 * SR)]) == 0
    assert max(abs(frame) for frame in frames[int(.6 * SR):]) > 200
    with pytest.raises(ValueError, match="no source audio"):
        extract_recorded_audio(clip, tmp_path / "none.wav", start=.5, seconds=.25)
