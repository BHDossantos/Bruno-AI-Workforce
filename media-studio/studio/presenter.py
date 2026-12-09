"""AI presenter: a still portrait + a voice line -> a lip-synced talking video. GPU only.

Engines (both Apache 2.0, commercial use allowed):
  infinitetalk  MeiGen-AI/InfiniteTalk on Wan2.1-I2V-14B-480P. Best lip sync and natural
                head/hand motion; image-to-video stays stable up to about a minute.
  wan-s2v       Wan-AI/Wan2.2-S2V-14B. Speech-to-video with more camera/body motion.
Not used: HunyuanVideo-Avatar (licence does not apply in the EU, UK or South Korea),
Wav2Lip (non-commercial), F5-TTS/XTTS voices (non-commercial weights).

The repos are cloned onto the GPU box by gpu/setup_pod.sh; paths come from env vars.
"""
import json, os, sys, tempfile
from pathlib import Path

from .util import run

INFINITETALK_DIR = Path(os.environ.get("INFINITETALK_DIR", "/workspace/InfiniteTalk"))
WAN_DIR = Path(os.environ.get("WAN22_DIR", "/workspace/Wan2.2"))
WEIGHTS = Path(os.environ.get("WEIGHTS_DIR", "/workspace/weights"))


def check_installation(engine: str) -> None:
    """Reject missing local setup before model loading; never downloads or rents anything."""
    if engine == "infinitetalk":
        required = (
            (INFINITETALK_DIR / "generate_infinitetalk.py", "file"),
            (WEIGHTS / "Wan2.1-I2V-14B-480P", "directory"),
            (WEIGHTS / "chinese-wav2vec2-base", "directory"),
            (WEIGHTS / "InfiniteTalk/single/infinitetalk.safetensors", "file"),
            (WEIGHTS / "lightx2v/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors", "file"),
        )
    elif engine == "wan-s2v":
        required = ((WAN_DIR / "generate.py", "file"), (WEIGHTS / "Wan2.2-S2V-14B", "directory"))
    else:
        raise ValueError(f"unsupported AI presenter engine: {engine}")
    missing = [str(path) for path, kind in required
               if not (path.is_file() and path.stat().st_size if kind == "file"
                       else path.is_dir() and any(path.iterdir()))]
    if missing:
        raise RuntimeError(f"{engine} setup incomplete: missing {', '.join(missing)}")


def talk(portrait: Path, voice_wav: Path, out_mp4: Path, prompt: str,
         engine: str = "infinitetalk", size: str = "infinitetalk-480", fast: bool = True) -> Path:
    if engine == "infinitetalk":
        return _infinitetalk(portrait, voice_wav, out_mp4, prompt, size, fast)
    if engine == "wan-s2v":
        return _wan_s2v(portrait, voice_wav, out_mp4, prompt)
    raise ValueError(engine)


def _vram_gb() -> float:
    try:
        import torch
        return torch.cuda.get_device_properties(0).total_memory / 2**30
    except Exception:
        return 0.0


def _infinitetalk(portrait, voice_wav, out_mp4, prompt, size, fast):
    spec = {"prompt": prompt, "cond_video": str(portrait.resolve()), "cond_audio": {"person1": str(voice_wav.resolve())}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(spec, f)
    cmd = [sys.executable, "generate_infinitetalk.py",
           "--ckpt_dir", WEIGHTS / "Wan2.1-I2V-14B-480P",
           "--wav2vec_dir", WEIGHTS / "chinese-wav2vec2-base",
           "--infinitetalk_dir", WEIGHTS / "InfiniteTalk/single/infinitetalk.safetensors",
           "--input_json", f.name, "--size", size, "--mode", "streaming",
           "--motion_frame", 9, "--save_file", Path(out_mp4).resolve().with_suffix("")]
    if fast:  # lightx2v distilled LoRA: 4 steps instead of 40 (~10x faster)
        cmd += ["--lora_dir", WEIGHTS / "lightx2v/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors",
                "--lora_scale", 1, "--sample_steps", 4, "--sample_text_guide_scale", 1,
                "--sample_audio_guide_scale", 2, "--sample_shift", 2]
    if os.environ.get("LOW_VRAM") == "1" or _vram_gb() < 40:  # 24 GB cards (RTX 3090/4090): offload DiT weights
        cmd += ["--num_persistent_param_in_dit", 0]
    try:
        run(cmd, cwd=INFINITETALK_DIR)
    finally:
        Path(f.name).unlink(missing_ok=True)
    return Path(out_mp4)


def _wan_s2v(portrait, voice_wav, out_mp4, prompt):
    run([sys.executable, "generate.py", "--task", "s2v-14B", "--size", "704*1024",
         "--ckpt_dir", WEIGHTS / "Wan2.2-S2V-14B", "--offload_model", "True", "--convert_model_dtype",
         "--prompt", prompt, "--image", portrait.resolve(), "--audio", voice_wav.resolve(), "--save_file", out_mp4.resolve()], cwd=WAN_DIR)
    return Path(out_mp4)
