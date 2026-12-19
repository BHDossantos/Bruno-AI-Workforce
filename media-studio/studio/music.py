"""Background music with ACE-Step (Apache 2.0). Replaces ElevenLabs Music. GPU recommended
(a 30 s bed renders in about a second on an A100/4090). Instrumental only, so no lyric rights issues;
prompts describe a mood, never an existing song or artist."""
from pathlib import Path


def bed(prompt: str, seconds: float, out_wav: Path, seed: int = 0) -> Path:
    from acestep.pipeline_ace_step import ACEStepPipeline
    pipe = ACEStepPipeline(checkpoint_dir=None, dtype="bfloat16")
    pipe(audio_duration=seconds, prompt=prompt, lyrics="[instrumental]", infer_step=27,
         guidance_scale=15, manual_seeds=str(seed), save_path=str(out_wav))
    return Path(out_wav)
