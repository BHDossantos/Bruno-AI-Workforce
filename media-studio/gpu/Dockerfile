# Worker image. Weights live on the network volume mounted at /runpod-volume (run setup_pod.sh there once),
# so the image stays small and cold starts only load models, not download them.
FROM pytorch/pytorch:2.6.0-cuda12.4-cudnn9-devel
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg git fonts-inter && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements-gpu.txt .
RUN pip install -r requirements-gpu.txt
COPY studio studio
COPY qa qa
COPY gpu/handler.py handler.py
ENV WORKSPACE=/runpod-volume INFINITETALK_DIR=/runpod-volume/InfiniteTalk WEIGHTS_DIR=/runpod-volume/weights \
    HF_HOME=/runpod-volume/hf PYTHONPATH=/app:/runpod-volume/InfiniteTalk
CMD ["python", "-u", "handler.py"]
