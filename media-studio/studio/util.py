import json, os, shutil, subprocess
from pathlib import Path

W, H, FPS = 1080, 1920, 30
SR = 48000


def run(cmd, **kw):
    """Run a command, raise with the tail of stderr if it fails."""
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"command failed ({r.returncode}): {' '.join(map(str, cmd))[:300]}\n{r.stderr[-2000:]}")
    return r


def duration(path) -> float:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path])
    return float(json.loads(r.stdout)["format"]["duration"])


def has_gpu() -> bool:
    """An NVIDIA GPU (needed for the AI presenter, FLUX stills and fast music)."""
    try:
        import torch  # noqa
        return torch.cuda.is_available()
    except Exception:
        return False


def best_device() -> str:
    """cuda (NVIDIA) > mps (Apple silicon Mac) > cpu. Voice and captions run on all three."""
    try:
        import torch
        if torch.cuda.is_available():
            return "cuda"
        if getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
            return "mps"
    except Exception:
        pass
    return "cpu"


def need(binary: str):
    if not shutil.which(binary):
        raise RuntimeError(f"{binary} not found on PATH")


def mkdir(p) -> Path:
    p = Path(p)
    p.mkdir(parents=True, exist_ok=True)
    return p

def configure_model_cache():
    """Respect host defaults unless MEDIA_STUDIO_CACHE names a writable cache root."""
    root = os.environ.get("MEDIA_STUDIO_CACHE")
    if not root:
        return
    root = Path(root).expanduser().resolve()
    # Set before importing the clients, which read these paths at import time.
    for key, child in (("HF_HOME", "huggingface"), ("PKUSEG_HOME", "pkuseg"), ("XDG_CACHE_HOME", "xdg")):
        if key not in os.environ:
            try:
                os.environ[key] = str(mkdir(root / child))
            except OSError as exc:
                raise RuntimeError(f"Model cache is not writable: {root}. Set MEDIA_STUDIO_CACHE to a writable directory.") from exc
