FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data

# FFmpeg for media work (ffprobe comes with it). DejaVu fonts + fontconfig are used
# by the Pillow caption renderer; libglib2.0-0 is needed by OpenCV headless.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg curl fontconfig fonts-dejavu-core libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Writable data folder (used by Docker Compose and by the Vercel worker daemon).
RUN mkdir -p /data

COPY requirements.txt requirements-worker.txt ./
RUN pip install --no-cache-dir -r requirements-worker.txt

COPY app ./app

# Whisper model cache lives in the data volume so it is not downloaded again.
ENV HF_HOME=/data/cache/huggingface

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
