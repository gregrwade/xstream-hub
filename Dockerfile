FROM node:22-slim AS frontend-builder
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.12-alpine

ENV PYTHONUNBUFFERED=1 \
    XTREAM_DATA_DIR=/data \
    XTREAM_DOWNLOADS_DIR=/downloads

RUN apk add --no-cache \
    ca-certificates \
    ffmpeg

WORKDIR /app

COPY pyproject.toml ./
COPY docs/README.md ./docs/README.md
COPY src/ ./src/
COPY --from=frontend-builder /frontend/dist ./frontend/dist

RUN pip install --no-cache-dir '.[web]'

RUN mkdir -p /data /downloads

ARG APP_VERSION=dev
ENV XSTREAM_VERSION=${APP_VERSION}

VOLUME ["/data", "/downloads"]
EXPOSE 5000

CMD ["xstream", "serve", "--host", "0.0.0.0", "--port", "5000"]
