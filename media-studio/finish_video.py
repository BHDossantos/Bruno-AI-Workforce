#!/usr/bin/env python3
"""Fix format and audio on existing drafts, then run the QA gate.

  python finish_video.py drafts/*.mp4 -o finished/ --brand bnb
"""
import argparse, json, subprocess, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from studio.finish import finish  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("videos", nargs="+")
ap.add_argument("-o", "--out", required=True)
ap.add_argument("--brand", required=True)
ap.add_argument("--caption", default="", help="post caption, for the CTA/hashtag checks")
a = ap.parse_args()
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
fails = 0
for v in a.videos:
    dst = out / Path(v).name
    rep = finish(Path(v), dst)
    print(json.dumps(rep))
    gate = [sys.executable, str(Path(__file__).parent / "qa" / "qa_gate.py"), str(dst), "--brand", a.brand,
            "--voice", "chatterbox"] + (["--caption", a.caption] if a.caption else [])
    fails += subprocess.call(gate) != 0
sys.exit(1 if fails else 0)
