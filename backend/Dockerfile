FROM python:3.12-slim

# Runs as an unprivileged user. UID/GID should match the owner of ./data on the host so the bind mount is writable:
#   docker compose build --build-arg TTM_UID=$(id -u) --build-arg TTM_GID=$(id -g)
ARG TTM_UID=1000
ARG TTM_GID=1000

RUN apt-get update && apt-get install -y --no-install-recommends libopus0 curl ffmpeg && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid ${TTM_GID} ttm && useradd --uid ${TTM_UID} --gid ${TTM_GID} --no-create-home --shell /usr/sbin/nologin ttm \
    && mkdir /data && chown ttm:ttm /data

WORKDIR /app
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# Exact, hash-checked versions (regenerate with: uv pip compile requirements.txt --python-version 3.12 --python-platform linux --generate-hashes -o requirements.lock)
COPY requirements.lock .
RUN pip install --require-hashes -r requirements.lock
COPY ttm ./ttm

ENV TTM_DATA_DIR=/data PYTHONUNBUFFERED=1
USER ttm
VOLUME /data
EXPOSE 8794
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://localhost:8794/v1/health || exit 1
CMD ["uvicorn", "ttm.main:app", "--host", "0.0.0.0", "--port", "8794", "--no-access-log"]
