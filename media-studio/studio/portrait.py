"""Presenter stills with FLUX.1 [schnell] (Black Forest Labs, Apache 2.0, commercial use allowed).
Replaces the Nano Banana step. Not FLUX.1 [dev]: its weights are non-commercial. GPU only."""
from pathlib import Path

_PIPE = None


def portrait(prompt: str, out_png: Path, seed: int = 0, width: int = 768, height: int = 1344) -> Path:
    global _PIPE
    import torch
    from diffusers import FluxPipeline
    if _PIPE is None:
        _PIPE = FluxPipeline.from_pretrained("black-forest-labs/FLUX.1-schnell", torch_dtype=torch.bfloat16)
        vram = torch.cuda.get_device_properties(0).total_memory / 2**30
        if vram >= 30:
            _PIPE.to("cuda")
        else:  # 12-24 GB cards: stream weights to the GPU as needed (slower, same picture)
            _PIPE.enable_model_cpu_offload()
    img = _PIPE(prompt, width=width, height=height, num_inference_steps=4, guidance_scale=0.0,
                generator=torch.Generator("cuda").manual_seed(seed)).images[0]
    Path(out_png).parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    return Path(out_png)
