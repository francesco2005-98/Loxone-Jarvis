FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl libgomp1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# Models are baked in so the running container never downloads anything.
# Kroko: German streaming Zipformer by Banafo, CC-BY-SA community model, https://huggingface.co/Banafo/Kroko-ASR
ARG WHISPER_MODELS="small base"
COPY fetch.py /app/fetch.py
RUN mkdir -p /models/whisper /models/speaker \
 && python -c "import os; from huggingface_hub import snapshot_download; [snapshot_download(f'Systran/faster-whisper-{m}', local_dir=f'/models/whisper/{m}', allow_patterns=['config.json', 'preprocessor_config.json', 'model.bin', 'tokenizer.json', 'vocabulary.*']) for m in os.environ['WHISPER_MODELS'].split()]" \
 && python fetch.py kroko /models \
 && curl -fsSL --retry 3 -o /models/speaker/wespeaker_en_voxceleb_resnet34_LM.onnx \
    https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/wespeaker_en_voxceleb_resnet34_LM.onnx \
 && chmod -R a+rX /models

# Parakeet TDT 0.6B v3 by NVIDIA, CC-BY-4.0, https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3: the second pair of ears.
RUN python fetch.py parakeet /models && chmod -R a+rX /models/parakeet

# VoxLock by Arbaz Siddiqui, Apache-2.0, https://github.com/arbazsiddiqui/voxlock: one voice out of several.
RUN python fetch.py voxlock /models && chmod -R a+rX /models/voxlock

COPY jarvis ./jarvis
COPY jarvis/voice/models /models/wake

RUN useradd --uid 10001 --system --no-create-home --shell /usr/sbin/nologin jarvis \
 && mkdir -p /data && chown jarvis /data

ENV JARVIS_DATA_DIR=/data \
    JARVIS_MODELS_DIR=/models \
    HF_HUB_OFFLINE=1 \
    HOME=/tmp

USER jarvis
EXPOSE 8510 8765
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s \
  CMD python -c "import os,urllib.request,sys; p=os.environ.get('JARVIS_HTTP_PORT','8510'); sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{p}/health',timeout=4).status==200 else 1)"
CMD ["python", "-m", "jarvis"]
