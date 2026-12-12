import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from studio.assemble import Spec
from studio import captions
from studio.util import configure_model_cache

@pytest.mark.parametrize("bad", [True, "0.8", 0.2, 3.0, float("nan")])
def test_reject_invalid_tempo(bad):
    with pytest.raises(ValueError, match="voice_tempo"):
        Spec(brand="learnnoelia", scenes=[], voice_tempo=bad)

def test_accept_slower_tempo(tmp_path):
    p = tmp_path / "s.yaml"
    p.write_text("brand: learnnoelia\nscenes: []\nvoice_tempo: 0.8\n")
    assert Spec.load(p).voice_tempo == .8

def test_writable_cache_dir_preserves_explicit_overrides(tmp_path, monkeypatch):
    monkeypatch.setenv("MEDIA_STUDIO_CACHE", str(tmp_path))
    monkeypatch.setenv("HF_HOME", str(tmp_path / "explicit"))
    monkeypatch.delenv("PKUSEG_HOME", raising=False)
    configure_model_cache()
    import os
    assert Path(os.environ["HF_HOME"]) == tmp_path / "explicit"
    assert Path(os.environ["PKUSEG_HOME"]) == tmp_path / "pkuseg"
    assert (tmp_path / "pkuseg").is_dir()

def test_timed_captions_use_decoded_pcm_not_pyav_path(monkeypatch):
    import numpy as np
    monkeypatch.setattr(captions.subprocess, "check_output", lambda cmd: np.array([0.0, 0.25], dtype=np.float32).tobytes())
    class Model:
        def __init__(self, *args, **kwargs):
            pass
        def transcribe(self, pcm, **kwargs):
            assert isinstance(pcm, np.ndarray)
            assert pcm.tolist() == [0.0, 0.25]
            assert kwargs == {"language": "es", "word_timestamps": True}
            return [SimpleNamespace(words=[SimpleNamespace(word=" Hola", start=0.2, end=0.6)])], None
    monkeypatch.setitem(sys.modules, "faster_whisper", SimpleNamespace(WhisperModel=Model))
    assert captions.whisper_words(Path("input.wav"), "es") == [("Hola", .2, .6)]

def test_recorded_presenter_runs_from_scene_script(tmp_path, monkeypatch):
    """Synthetic video + tone proves the import/render path, not human lip sync."""
    import subprocess
    from studio.assemble import build
    from studio.util import duration
    monkeypatch.setattr(captions, "whisper_words", lambda *a: None)
    clip = tmp_path / "camera.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=180x320:r=30",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", "4",
                    "-c:v", "libx264", "-c:a", "aac", str(clip)], check=True)
    specfile = tmp_path / "presenter.yaml"
    specfile.write_text(
        "brand: learnnoelia\nvoice_tempo: 0.8\nscenes:\n"
        "  - kind: recorded_presenter\n    video: camera.mp4\n    start: 0.5\n    seconds: 2.5\n"
        "    line: Test fixture only.\nend_card:\n  title: LearnNoelia\n"
    )
    output = tmp_path / "presenter.mp4"
    report = build(Spec.load(specfile), output)
    assert report["scenes"] == [{"kind":"recorded_presenter","seconds":2.5,"audio":"original"}]
    assert abs(duration(output) - 3.5) < 0.10   # un-stretched recording + short silent end card
    subprocess.run(["ffmpeg", "-v", "error", "-i", str(output), "-f", "null", "-"], check=True)


def test_strict_presenter_rejects_stills_and_no_cuda(monkeypatch):
    from studio import assemble
    with pytest.raises(ValueError, match="no AI presenter"):
        assemble.require_ai_presenter(Spec(brand="learnnoelia", scenes=[assemble.Scene(kind="still", line="Hello")]))
    monkeypatch.setattr(assemble, "has_gpu", lambda: False)
    spec = Spec(brand="learnnoelia", scenes=[assemble.Scene(kind="presenter", line="Hello")])
    with pytest.raises(RuntimeError, match="no CUDA GPU"):
        assemble.require_ai_presenter(spec)


def test_strict_presenter_rejects_missing_engine_files(tmp_path, monkeypatch):
    from studio import presenter
    monkeypatch.setattr(presenter, "INFINITETALK_DIR", tmp_path / "engine")
    monkeypatch.setattr(presenter, "WEIGHTS", tmp_path / "weights")
    with pytest.raises(RuntimeError, match="generate_infinitetalk.py"):
        presenter.check_installation("infinitetalk")
