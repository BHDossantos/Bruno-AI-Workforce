#!/usr/bin/env bash
# One-time setup of a GPU box (RunPod pod or any Linux + NVIDIA). Idempotent.
# Needs ~150 GB disk on /workspace (keep it on a network volume so weights download once)
# and a GPU with 48 GB+ (L40S, A6000, A100, H100). A 24 GB RTX 4090 works with LOW_VRAM=1 (slower).
set -euo pipefail
W=${WORKSPACE:-/workspace}; mkdir -p "$W/weights"; cd "$W"
python -m pip install -U pip "huggingface_hub[cli]"

# Voice + captions + stills + music (all permissive licences)
python -m pip install chatterbox-tts faster-whisper diffusers transformers accelerate sentencepiece pyyaml runpod
[ -d ACE-Step ] || git clone --depth 1 https://github.com/ace-step/ACE-Step && python -m pip install -e ACE-Step

# Presenter: InfiniteTalk (Apache 2.0) on Wan2.1-I2V-14B-480P (Apache 2.0)
[ -d InfiniteTalk ] || git clone --depth 1 https://github.com/MeiGen-AI/InfiniteTalk
python -m pip install -r InfiniteTalk/requirements.txt
python -m pip install flash-attn --no-build-isolation || echo "flash-attn build failed; InfiniteTalk falls back to sdpa"
cd "$W/weights"
huggingface-cli download Wan-AI/Wan2.1-I2V-14B-480P --local-dir Wan2.1-I2V-14B-480P
huggingface-cli download TencentGameMate/chinese-wav2vec2-base --local-dir chinese-wav2vec2-base
huggingface-cli download TencentGameMate/chinese-wav2vec2-base model.safetensors --revision refs/pr/1 --local-dir chinese-wav2vec2-base
huggingface-cli download MeiGen-AI/InfiniteTalk --local-dir InfiniteTalk
# 4-step distilled LoRA (lightx2v, Apache 2.0) - check the file name on the repo before the first run
huggingface-cli download Kijai/WanVideo_comfy Lightx2v/lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors --local-dir lightx2v-src
mkdir -p lightx2v && cp lightx2v-src/Lightx2v/*.safetensors lightx2v/
# Optional second engine: Wan2.2-S2V-14B (Apache 2.0)
if [ "${WITH_WAN_S2V:-0}" = 1 ]; then
  (cd "$W" && [ -d Wan2.2 ] || git clone --depth 1 https://github.com/Wan-Video/Wan2.2 && python -m pip install -r Wan2.2/requirements.txt)
  huggingface-cli download Wan-AI/Wan2.2-S2V-14B --local-dir Wan2.2-S2V-14B
fi
echo "setup done"
