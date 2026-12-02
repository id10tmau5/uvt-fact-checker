# ==============================================================================
#  Script Name      : Dockerfile
#  Author           : Rocky Cooper (id10tmau5)
#  Version          : 2.1.0
#  Description      : Container image for UVT Fact Checker: the web interface
#                     (default) or any 'uvt' command, with nothing installed on
#                     the host but Docker. Runs as an unprivileged user; keys,
#                     settings, reports and Whisper models live in the /data
#                     volume. CPU-only PyTorch keeps the image smaller.
#  Requirements     : Docker (or Podman); internet access while building
#  Associated Files : compose.yaml, .dockerignore, requirements.txt,
#                     src/uvt/, scripts/build.py, README.md (Docker section)
# ==============================================================================
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UVT_HOME=/data \
    UVT_NO_BANNER=1

# ffmpeg reads the audio; ca-certificates for HTTPS. Nothing else from apt.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
 && rm -rf /var/lib/apt/lists/*

# CPU-only PyTorch first (Whisper would otherwise pull the much larger CUDA build), then the rest.
COPY requirements.txt /tmp/requirements.txt
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch \
 && pip install -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt

# Build the single-file app and keep only it.
WORKDIR /opt/uvt
COPY src ./src
COPY scripts/build.py ./scripts/build.py
RUN python scripts/build.py build --output /opt/uvt/uvt.pyz && rm -rf src scripts

# Never run as root; /data holds everything UVT saves.
RUN useradd --create-home --uid 10001 uvt && mkdir -p /data && chown uvt:uvt /data
USER uvt
VOLUME ["/data"]
EXPOSE 8787

ENTRYPOINT ["python", "/opt/uvt/uvt.pyz"]
# The web interface listens on all interfaces inside the container; publish it to
# 127.0.0.1 on the host (see compose.yaml) so only this computer can reach it.
CMD ["--gui", "--host", "0.0.0.0", "--port", "8787", "--no-browser"]
