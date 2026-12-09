# media-studio: our own short-video pipeline (replaces per-video ElevenLabs spend)

Makes the business brands' 9:16 reels (B&B, Thrust, LearnNoelia, Lovera, SavoryMind, Foundation)
with an AI presenter talking to camera, a human-sounding voice, b-roll, burned captions, a music bed
and an end card. Every model is open source **with a licence that allows commercial use**, and runs
on a GPU we rent by the minute, so a video costs cents instead of dollars.

Status (Dec 8, 2026): code done; CPU assembly tested; voice, presenter, stills and music written
against each project's documented interface but **not run on real models yet** (the build machine can't
download model weights). Laptop mode added: everything except the moving presenter runs without a GPU. They need a rented GPU
(first test run about $5-10). Sample scripts' wording is not approved copy.

## What ElevenLabs does for us today, and what replaces it

ElevenLabs is mostly a front end to other companies' models (Veo, HeyGen, Sync, Nano Banana).
We match each feature with open models. Nothing is copied or extracted from ElevenLabs.

| Job | Today (ElevenLabs) | Ours | Licence |
|---|---|---|---|
| Voice (TTS) | Eleven v3/v4 | Chatterbox / Chatterbox Multilingual (Resemble AI), 23 languages incl. en/it/es/pt | MIT |
| Brand voice | Voice Design | Chatterbox zero-shot clone from a 10-20 s licensed reference clip | MIT |
| AI presenter talking | HeyGen Avatar / Veo dialogue | InfiniteTalk (MeiGen) on Wan2.1-I2V-14B, 4-step lightx2v LoRA | Apache 2.0 |
| Presenter, more motion | Veo / Seedance | Wan2.2-S2V-14B (optional second engine) | Apache 2.0 |
| Lip-sync onto existing footage | Sync Lipsync | InfiniteTalk video-to-video mode | Apache 2.0 |
| Stills / cast pictures | Nano Banana | FLUX.1 [schnell] (not [dev], which is non-commercial) | Apache 2.0 |
| Music bed | Eleven Music | ACE-Step, instrumental only | Apache 2.0 |
| Captions / dialogue check | Scribe | faster-whisper (Whisper small) | MIT |
| Edit, mix, loudness | Composition / sandbox | ffmpeg (`studio/assemble.py`) | LGPL/GPL tool, not shipped |

Ruled out: HunyuanVideo-Avatar (Tencent licence does not apply in the EU, UK or South Korea; we are in Rome),
Wav2Lip (non-commercial), F5-TTS and XTTS-v2 voices (non-commercial weights), LTX-2 (own community licence,
not needed), FusionX LoRA (mixed-source merge; we use lightx2v instead).
Still to confirm on the first run: the licence on TencentGameMate/chinese-wav2vec2-base (InfiniteTalk's
audio encoder) and the exact lightx2v LoRA file name.

Voice references: only clips we have rights to (a hired voice actor with a written release, or Bruno).
Never clone a real person without consent, and don't feed ElevenLabs outputs in as references.
Chatterbox adds an inaudible Perth watermark to every file; keep it.

## How a video is made

`scripts/*.yaml` describes scenes. Each scene has the line that is spoken over it and a picture:

- `presenter`: AI person saying the line (portrait still + voice -> InfiniteTalk). GPU.
- `still`: slow push-in on a picture. CPU.
- `clip`: our footage or licensed stock, cropped to 9:16. CPU.
- any scene can take `audio:` to use a real recording instead of TTS.

`studio/assemble.py` then: voices each line (Chatterbox), renders each scene, adds an end card, times
captions (Whisper word timings, or the script if Whisper isn't available), ducks the music under the
voice, normalises to -14 LUFS / -1.5 dBTP and encodes 1080x1920 H.264. `qa/qa_gate.py` (same gate as
content-qa) runs after.

```bash
python make_video.py scripts/learnnoelia-sunday.yaml -o out/ln.mp4 --qa
python -m pytest -q tests/      # CPU smoke test, needs ffmpeg with libass
```

## Running cost (estimates, Dec 4 2026 list prices)

Today: the six Dec 3 story videos cost about $35.20 in ElevenLabs credits, about **$5.90 per 30 s video**,
almost all of it Veo shots and upscales.

Ours: GPU minutes only. InfiniteTalk at 480p with the 4-step LoRA is an estimate of 10-15 min of an L40S
(48 GB) per 30 s of presenter (to be measured on the first run). RunPod L40S is $1.09/h on demand,
$1.89/h serverless; RTX 4090 $0.34-0.89/h.

| Per 30 s video | ElevenLabs now | Ours |
|---|---|---|
| Full presenter | ~$5.90 | ~$0.25-0.50 |
| One presenter scene + b-roll | ~$3-5 | ~$0.10-0.20 |
| Voice + stills only | ~$0.50 | ~$0.02 |

| Per month | ElevenLabs now | Ours |
|---|---|---|
| Current plan, ~2 reels per business per week (~45) | ~$265 | ~$20 GPU + ~$10 storage |
| Every one of 5 a day x 5 businesses a full presenter video (750) | ~$4,400 | ~$190-375 GPU + ~$10 storage |

750 videos at ~13 min each is ~160 GPU hours a month, about 5.5 h a day on one GPU, so one serverless
worker covers it. Storage: ~150 GB network volume for weights at ~$0.07/GB/month.

## Run it on Bruno's computer (free, no GPU)

Voice, captions, stills, clips and the edit all run on a normal Mac (Apple silicon) or PC. Only the moving
AI presenter needs an NVIDIA GPU; without one, presenter scenes show the presenter still with a slow push-in.

```bash
git clone https://github.com/BHDossantos/Bruno-AI-Workforce && cd Bruno-AI-Workforce/media-studio
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-local.txt        # plus ffmpeg (Mac: brew install ffmpeg)
python doctor.py --download                  # checks the setup, downloads the voice models once (~3 GB)
# put three teacher stills in assets/cast/ (names in scripts/learnnoelia-local.yaml), then:
python make_video.py scripts/learnnoelia-local.yaml -o out/ln-local.mp4 --qa
```

A 30 s video takes a few minutes on a laptop CPU, less on Apple silicon. Listen to it before anything else:
the voice has to pass the human-voice gate in the content standard.

## Deploy (RunPod, scale to zero)

1. RunPod account with ~$25 credit (Bruno's to open; any GPU cloud with Docker works the same).
2. Network volume, 150 GB, in an EU data centre. Start one L40S pod on it, run `gpu/setup_pod.sh`
   (downloads ~110 GB of weights once, about 30-60 min), render the two sample scripts, check them with
   `qa/qa_gate.py` and by eye against the content standard. Stop the pod. Test cost about $5-10.
3. Build `gpu/Dockerfile` (context: this folder), push it, create a serverless endpoint on the same
   volume, max workers 1, idle timeout 60 s, so nothing bills between batches.
4. The content routine posts `{spec, assets, upload_url}` jobs to the endpoint and gets back finished mp4s.

## Honest limits

- Presenter videos are one person talking to camera with natural head and hand motion. Veo's multi-person
  action scenes (someone walks in, a phone call, a couple cooking) are beyond these models; write stories
  as presenter-led testimonials plus b-roll.
- 480p generation is upscaled to 1080x1920, so it's a little softer than the Veo + Topaz videos. 720p mode
  costs about twice the GPU time.
- Italian and Spanish voices are less proven than English in Chatterbox; listen before using.

## First presenter acceptance test

Use an original, permission-cleared, vertical 15–25 second video filmed with the
presenter speaking on camera. Pick a centered frame and a quiet room. The
recorded-presenter route keeps the clip’s own audio and never substitutes or
clones a voice. Stock synthetic narration and a talking avatar are separate
routes. CPU still fallback is not an on-camera presenter pass.

```yaml
brand: learnnoelia
lang: en
label: null
scenes:
  - kind: recorded_presenter
    video: approved-Presenter.mp4
    start: 0
    seconds: 15
    line: "Write the approved transcript here for caption fallback."
end_card:
  title: LearnNoelia
  sub: learnnoelia.com
```

Run `python make_video.py presenter.yaml -o out/presenter.mp4 --qa`. Review
original speech, captions, framing and lip sync on a phone before release.
For stock or detached narration, add `voice_tempo: 0.8` to the scene script
for the slower pacing used in the Spanish test. The control preserves pitch
and deliberately does not stretch the presenter’s own clip. When there is no
music, the default end card is short enough to avoid unnecessary dead air.

On a restricted computer, set `MEDIA_STUDIO_CACHE` to a writable directory
before running the studio. This configures the Hugging Face and tokenizer
caches without changing HOME; any individually configured caches take
precedence. Install `requirements-local.txt` inside a virtual environment.
`python doctor.py` checks the watermark dependency before model inference.

### AI-generated presenter acceptance (no filming needed)

For the script-to-avatar path, use an original synthetic presenter portrait or a
portrait cleared for any intended likeness use. This path does not require
recorded footage of Bruno or a voice clone. A stock voice can drive the synthetic
presenter's speech. Run the first short test with:

```bash
python make_video.py ai-presenter.yaml -o out/ai-presenter.mp4 --require-ai-presenter --qa
```

The strict flag rejects missing CUDA support or missing local presenter setup
instead of rendering a still. Passing preflight does not prove inference,
lip synchronization, commercial rights for all model components, or throughput.
On the target GPU, render one short synthetic sample, then inspect actual head
motion, lips against audio, captions and timing on a phone. Only then benchmark
a representative batch across the five brands. Do not publish from preflight.
