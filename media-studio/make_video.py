#!/usr/bin/env python3
"""Render one short video from a scene script.

  python make_video.py scripts/learnnoelia-sunday.yaml -o out/learnnoelia-sunday.mp4 [--qa]

Synthetic presenter scenes require an NVIDIA GPU. CPU mode can use a recorded presenter
clip with its own audio, or make a captioned video from stills and stock narration.
"""
import argparse, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from studio.assemble import Spec, build, require_ai_presenter  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("script")
ap.add_argument("-o", "--out", required=True)
ap.add_argument("--qa", action="store_true", help="run qa/qa_gate.py on the result")
ap.add_argument("--require-ai-presenter", action="store_true",
                help="fail if a generated talking presenter cannot run; never fall back to a still")
a = ap.parse_args()

spec = Spec.load(Path(a.script))
if a.require_ai_presenter:
    try:
        require_ai_presenter(spec)
    except (RuntimeError, ValueError) as exc:
        ap.exit(2, f"Presenter not ready: {exc}\n")
rep = build(spec, Path(a.out))
print(json.dumps(rep, indent=2))
if a.qa:
    gate = Path(__file__).parent / "qa" / "qa_gate.py"
    cap = " ".join(s.line for s in spec.scenes) + f" {spec.card_title} {spec.card_sub}"
    engine = "chatterbox" if any(s.kind != "recorded_presenter" and not s.audio for s in spec.scenes) else "recorded"
    sys.exit(subprocess.call([sys.executable, str(gate), a.out, "--brand", spec.brand, "--caption", cap,
                              "--voice", engine]))
