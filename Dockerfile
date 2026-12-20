FROM node:22-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM ubuntu:24.04

ARG APP_VERSION=dev

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    XTREAM_DATA_DIR=/data \
    XTREAM_DOWNLOADS_DIR=/downloads \
    XSTREAM_VERSION=${APP_VERSION}

RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 \
    python3-venv \
    python3-pip \
    ca-certificates \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN python3 -m venv /opt/venv

COPY pyproject.toml ./
COPY docs/README.md ./docs/README.md
COPY src/ ./src/
COPY --from=frontend-builder /frontend/dist ./frontend/dist

RUN pip install --no-cache-dir '.[web]'

RUN mkdir -p /data /downloads

VOLUME ["/data", "/downloads"]
EXPOSE 5000

CMD ["xstream", "serve", "--host", "0.0.0.0", "--port", "5000"]
