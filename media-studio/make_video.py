#!/usr/bin/env python3
"""Render one short video from a scene script.

  python make_video.py scripts/learnnoelia-sunday.yaml -o out/learnnoelia-sunday.mp4 [--qa]

Presenter scenes and TTS need the GPU box (see gpu/). Still/clip scenes with a recorded
`audio:` file render on any machine with ffmpeg.
"""
import argparse, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from studio.assemble import Spec, build  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("script")
ap.add_argument("-o", "--out", required=True)
ap.add_argument("--qa", action="store_true", help="run qa/qa_gate.py on the result")
a = ap.parse_args()

spec = Spec.load(Path(a.script))
rep = build(spec, Path(a.out))
print(json.dumps(rep, indent=2))
if a.qa:
    gate = Path(__file__).parent / "qa" / "qa_gate.py"
    cap = " ".join(s.line for s in spec.scenes) + f" {spec.card_title} {spec.card_sub}"
    sys.exit(subprocess.call([sys.executable, str(gate), a.out, "--brand", spec.brand, "--caption", cap,
                              "--voice", "chatterbox"]))
