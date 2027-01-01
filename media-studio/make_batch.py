#!/usr/bin/env python3
"""Render a folder of scene scripts, spread across every NVIDIA GPU on the machine, then QA each video.

  python make_batch.py scripts/batch-dec9 -o out/batch-dec9            # all GPUs
  python make_batch.py scripts/batch-dec9 -o out/batch-dec9 --only bnb-02-cloud-bill   # one test video

Stage 1 draws any missing presenter/still pictures once (so a brand's presenter is the same in every video).
Stage 2 renders the videos, one worker per GPU. Stage 3 writes out/.../summary.csv with the QA result per video.
Nothing is posted anywhere.
"""
import argparse, csv, json, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from studio.assemble import Spec  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("folder")
ap.add_argument("-o", "--out", required=True)
ap.add_argument("--only", nargs="*", help="script names (without .yaml) to render")
ap.add_argument("--gpus", type=int, default=None, help="how many GPUs to use (default: all)")
a = ap.parse_args()

files = sorted(Path(a.folder).glob("*.yaml"))
if a.only:
    files = [f for f in files if f.stem in a.only]
out = Path(a.out); out.mkdir(parents=True, exist_ok=True)

# Stage 1: pictures (one process, so shared presenter files are drawn once)
need = []
for f in files:
    for sc in Spec.load(f).scenes:
        if sc.kind == "presenter" and sc.portrait and not Path(sc.portrait).exists() and sc.portrait_prompt:
            need.append((sc.portrait, sc.portrait_prompt))
        if sc.kind == "still" and sc.image and not Path(sc.image).exists() and sc.image_prompt:
            need.append((sc.image, sc.image_prompt))
seen = set()
need = [(p, q) for p, q in need if not (p in seen or seen.add(p))]
if need:
    from studio.portrait import portrait
    for n, (path, prompt) in enumerate(need):
        print(f"[pictures] {n+1}/{len(need)} {Path(path).name}", flush=True)
        portrait(prompt, Path(path), seed=n)

# Stage 2: render, one worker per GPU
try:
    import torch
    n_gpu = torch.cuda.device_count()
except Exception:
    n_gpu = 0
workers = max(1, min(a.gpus or n_gpu or 1, len(files)))


def render(job):
    i, f = job
    env = dict(os.environ)
    if n_gpu:
        env["CUDA_VISIBLE_DEVICES"] = str(i % workers)
    mp4 = out / f"{f.stem}.mp4"
    log = out / f"{f.stem}.log"
    with open(log, "w") as fh:
        r = subprocess.run([sys.executable, str(HERE / "make_video.py"), str(f), "-o", str(mp4), "--qa"],
                           stdout=fh, stderr=subprocess.STDOUT, env=env, cwd=HERE)
    return f.stem, mp4.exists(), r.returncode == 0, log


rows = []
with ThreadPoolExecutor(workers) as ex:
    for stem, made, qa_ok, log in ex.map(render, enumerate(files)):
        print(f"[video] {stem}: {'made' if made else 'FAILED'}, QA {'PASS' if qa_ok else 'FAIL'} (log {log.name})", flush=True)
        rows.append({"video": stem, "made": made, "qa_auto_pass": qa_ok, "log": log.name,
                     "human_voice": "", "would_a_stranger_watch": "", "reviewer": ""})
with open(out / "summary.csv", "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
print(json.dumps({"videos": len(rows), "made": sum(r["made"] for r in rows),
                  "qa_auto_pass": sum(r["qa_auto_pass"] for r in rows)}))
