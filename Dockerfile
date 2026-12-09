FROM node:24-bookworm-slim AS frontend

WORKDIR /build
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci
COPY apps/web/index.html apps/web/tsconfig.json apps/web/vite.config.ts ./
COPY apps/web/src ./src
RUN npm run build

FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Ho_Chi_Minh \
    CPSAT_WORKERS=2 \
    COMPRESSION_TIME_BUDGET=15 \
    PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
    SCHEDULE_WEB_DATA_DIR=/data \
    SCHEDULE_WEB_DIST=/app/web \
    PORT=8501

WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml requirements.txt ./
COPY src ./src
COPY database ./database
RUN pip install --no-cache-dir ".[ocr]" \
    && PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True python -c "import cv2, paddle, tesserocr; from paddleocr import PaddleOCR" \
    && mkdir -p /data && chmod 777 /data
COPY --from=frontend /build/dist /app/web

EXPOSE 8501
CMD ["sh", "-c", "exec python -m uvicorn backend.web.app:app --host 0.0.0.0 --port ${PORT:-8501}"]
