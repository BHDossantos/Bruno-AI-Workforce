#!/usr/bin/env python3
"""Check this machine can run media-studio: python deps, ffmpeg with libass, device, model downloads."""
import importlib, shutil, subprocess, sys

from studio.util import best_device, configure_model_cache, has_gpu

configure_model_cache()

ok = True
def line(name, good, detail=""):
    global ok
    ok &= bool(good)
    print(f"{'OK  ' if good else 'FAIL'} {name} {detail}")

line("python >= 3.10", sys.version_info >= (3, 10), sys.version.split()[0])
ff = shutil.which("ffmpeg")
line("ffmpeg on PATH", ff, ff or "(Mac: brew install ffmpeg)")
if ff:
    f = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True).stdout
    line("ffmpeg has libass (captions)", " ass " in f)
for mod in ("yaml", "torch", "chatterbox", "faster_whisper"):
    try:
        importlib.import_module(mod)
        line(f"import {mod}", True)
    except Exception as e:
        line(f"import {mod}", False, f"({e.__class__.__name__}) pip install -r requirements-local.txt")
try:
    from perth import PerthImplicitWatermarker
    line("Perth watermark support", callable(PerthImplicitWatermarker), "(install requirements-local.txt if missing)")
except ImportError:
    line("Perth watermark support", False, "(install requirements-local.txt)")
print(f"INFO device for voice: {best_device()}; AI presenter: {'GPU available' if has_gpu() else 'no NVIDIA GPU, presenter scenes become stills'}")
if "--download" in sys.argv:
    from studio.voice import _model
    for lang, name in (("en", "English"), ("es", "multilingual")):
        try:
            _model(lang, best_device())
            line(f"Chatterbox {name} weights", True)
        except Exception as exc:
            line(f"Chatterbox {name} weights", False, f"({type(exc).__name__}: {exc})")
sys.exit(0 if ok else 1)
