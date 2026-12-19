"""CPU smoke test: still + clip scenes with recorded audio, end card, music, captions.
Run: python -m pytest -q tests/  (needs ffmpeg with libass)"""
import subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.assemble import Scene, Spec, build  # noqa: E402
from studio.util import duration  # noqa: E402


def _ff(*a):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *map(str, a)], check=True)


def test_build(tmp_path):
    img = tmp_path / "a.png"; _ff("-f", "lavfi", "-i", "testsrc2=s=1280x960", "-frames:v", 1, img)
    clip = tmp_path / "c.mp4"; _ff("-f", "lavfi", "-i", "testsrc=s=1920x1080:r=30", "-t", 2, clip)
    # speech-like stand-in: a modulated tone (real runs use Chatterbox or a recorded voice)
    v1 = tmp_path / "v1.wav"; _ff("-f", "lavfi", "-i", "sine=f=220:d=2.4", "-af", "tremolo=f=5:d=0.8", v1)
    v2 = tmp_path / "v2.wav"; _ff("-f", "lavfi", "-i", "sine=f=180:d=3.1", "-af", "tremolo=f=4:d=0.8", v2)
    music = tmp_path / "m.wav"; _ff("-f", "lavfi", "-i", "sine=f=440:d=5", "-af", "volume=0.3", music)
    spec = Spec(brand="bnb", music=str(music), card_title="From idea to operations.", card_sub="bnbglobal.net",
                scenes=[Scene(kind="still", image=str(img), audio=str(v1), line="Customers can't log in, again."),
                        Scene(kind="clip", video=str(clip), audio=str(v2), line="Okay. I know who to call. Get me B&B.")])
    out = tmp_path / "out.mp4"
    rep = build(spec, out)
    assert out.exists()
    assert abs(duration(out) - rep["seconds"]) < 0.1
    assert 7 < rep["seconds"] < 10   # 0.2 + 2.4 + .3 + 3.1 + .3 + 2.6


def test_presenter_falls_back_to_still_without_gpu(tmp_path):
    img = tmp_path / "p.png"; _ff("-f", "lavfi", "-i", "testsrc2=s=768x1344", "-frames:v", 1, img)
    v1 = tmp_path / "v1.wav"; _ff("-f", "lavfi", "-i", "sine=f=200:d=2.0", "-af", "tremolo=f=5:d=0.8", v1)
    spec = Spec(brand="learnnoelia", card_title="Try it free", card_sub="learnnoelia.com",
                scenes=[Scene(kind="presenter", portrait=str(img), audio=str(v1), line="Ninety-two exams. Again.")])
    rep = build(spec, tmp_path / "o.mp4")
    assert "presenter shown as a still" in " ".join(rep.get("notes", []))


def test_finish_fixes_852x1280_16k(tmp_path):
    from studio.finish import finish, probe
    src = tmp_path / "draft.mp4"
    _ff("-f", "lavfi", "-i", "testsrc2=s=852x1280:r=25", "-f", "lavfi", "-i", "sine=f=300:d=4:sample_rate=16000",
        "-t", 4, "-c:v", "libx264", "-c:a", "aac", "-ar", 16000, "-ac", 1, src)
    rep = finish(src, tmp_path / "out.mp4")
    s = probe(tmp_path / "out.mp4")
    v = [x for x in s if x["codec_type"] == "video"][0]
    a = [x for x in s if x["codec_type"] == "audio"][0]
    assert (v["width"], v["height"]) == (1080, 1920)
    assert a["sample_rate"] == "48000" and a["channels"] == 2
    assert rep["warning"]
