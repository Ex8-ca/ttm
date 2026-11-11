# TTM voice service (Chatterbox TTS). Needs an NVIDIA GPU with the NVIDIA Container Toolkit; 16 GB cards have plenty of room (~3.5 GB).
# CUDA 12.8 wheels run on everything from GTX 10-series to RTX 50-series (Blackwell). Only the host's NVIDIA driver is needed.
FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libsndfile1 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 HF_HOME=/cache/huggingface TTS_VOICES_DIR=/voices

# torch first, from the CUDA 12.8 index (the chatterbox-tts package pins torch 2.6, which has no Blackwell kernels, so it is
# installed with --no-deps below and its other requirements are listed explicitly).
RUN pip install torch==2.7.1 torchaudio==2.7.1 --index-url https://download.pytorch.org/whl/cu128

COPY requirements.txt .
RUN pip install -r requirements.txt && pip install --no-deps chatterbox-tts==0.1.4

COPY server.py .
VOLUME ["/voices", "/cache"]
EXPOSE 8780
HEALTHCHECK --interval=30s --timeout=10s --start-period=300s --retries=3 CMD curl -fsS http://localhost:8780/health || exit 1
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8780", "--no-access-log"]
