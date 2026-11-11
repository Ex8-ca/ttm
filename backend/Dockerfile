FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libopus0 curl ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ttm ./ttm
ENV TTM_DATA_DIR=/data PYTHONUNBUFFERED=1
VOLUME /data
EXPOSE 8794
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://localhost:8794/v1/health || exit 1
CMD ["uvicorn", "ttm.main:app", "--host", "0.0.0.0", "--port", "8794", "--no-access-log"]
