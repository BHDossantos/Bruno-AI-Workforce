"""Presenter stills with FLUX.1 [schnell] (Black Forest Labs, Apache 2.0, commercial use allowed).
Replaces the Nano Banana step. Not FLUX.1 [dev]: its weights are non-commercial. GPU only."""
from pathlib import Path

_PIPE = None


def portrait(prompt: str, out_png: Path, seed: int = 0, width: int = 768, height: int = 1344) -> Path:
    global _PIPE
    import torch
    from diffusers import FluxPipeline
    if _PIPE is None:
        _PIPE = FluxPipeline.from_pretrained("black-forest-labs/FLUX.1-schnell", torch_dtype=torch.bfloat16).to("cuda")
    img = _PIPE(prompt, width=width, height=height, num_inference_steps=4, guidance_scale=0.0,
                generator=torch.Generator("cuda").manual_seed(seed)).images[0]
    img.save(out_png)
    return Path(out_png)
