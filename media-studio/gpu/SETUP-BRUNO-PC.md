# Running media-studio on Bruno's computer (his GPUs, no rental, no per-video fee)

For Jen. Bruno says his computer has three GPUs. First confirm what they are:

    nvidia-smi        # Windows: in PowerShell; shows each NVIDIA card and its memory

- NVIDIA cards: go on below. On Windows, run everything inside WSL2 (Ubuntu); the NVIDIA driver on
  Windows already exposes the cards to WSL2. InfiniteTalk and its speed-ups are Linux-only.
- Not NVIDIA (AMD, Intel, or a Mac): the moving presenter won't run locally; use laptop mode
  (README, "Run it on Bruno's computer") and tell Livia in the Handoff log.

Memory per card decides speed: 48 GB+ runs the presenter at full speed; 24 GB works with
offloading (automatic, slower); under 16 GB is too small for the presenter.

## One-time setup (WSL2 Ubuntu or Linux, ~150 GB free disk, about an hour of downloads)

    sudo apt-get install -y ffmpeg git python3-venv fonts-inter
    git clone -b media-studio-open-pipeline https://github.com/BHDossantos/Bruno-AI-Workforce
    cd Bruno-AI-Workforce/media-studio
    python3 -m venv .venv && source .venv/bin/activate
    pip install torch torchaudio --index-url https://download.pytorch.org/whl/cu124
    pip install -r requirements-gpu.txt
    WORKSPACE=$HOME/studio-models bash gpu/setup_pod.sh
    export INFINITETALK_DIR=$HOME/studio-models/InfiniteTalk WEIGHTS_DIR=$HOME/studio-models/weights
    export PYTHONPATH=$PWD:$INFINITETALK_DIR
    python doctor.py --download

FLUX.1 [schnell] (presenter and b-roll pictures) asks you to accept its licence on Hugging Face and
sign in with `huggingface-cli login` before the download. That is Bruno's account and his click.

## First test video (one, then stop and check)

    python make_batch.py scripts/batch-dec9 -o out/batch-dec9 --only bnb-02-cloud-bill

Watch and listen to out/batch-dec9/bnb-02-cloud-bill.mp4 before rendering the rest. Check: does the
voice sound like a person, do the lips match, does the face stay the same person, would a stranger
watch it. Write the answer in the Handoff log. Livia checks it against the content standard too.

## The batch (16 videos, all three GPUs)

    python make_batch.py scripts/batch-dec9 -o out/batch-dec9

out/batch-dec9/summary.csv lists every video with its automatic QA result; fill in the human columns.
Upload the finished files to the Drive folder "Handoff between Livia and Jen" for review.
Nothing gets posted without Bruno's yes on the finished batch.
