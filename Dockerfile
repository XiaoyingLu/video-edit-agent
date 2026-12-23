FROM python:3.11-slim AS app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m pip install --no-cache-dir ".[transcription]"

WORKDIR /workspace

ENTRYPOINT ["video-agent"]


# Dependencies of the web app, for the browser test.
FROM node:22-slim AS web-dependencies

WORKDIR /web

COPY web/package.json web/package-lock.json ./

RUN npm ci


# The app with a browser, the web app and the browser test. See browser_tests/README.md.
FROM app AS browser-test

RUN apt-get update \
    && apt-get install -y --no-install-recommends chromium \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

RUN python -m pip install --no-cache-dir ".[browser-test]"

COPY --from=web-dependencies /usr/local/bin/node /usr/local/bin/node
COPY --from=web-dependencies /web/node_modules ./web/node_modules
COPY web/index.html web/package.json web/tsconfig.json web/vite.config.ts ./web/
COPY web/src ./web/src
COPY tests/fake_ollama.py ./tests/
COPY browser_tests ./browser_tests

ENTRYPOINT ["python", "-m", "pytest", "browser_tests"]


# The default image is the app alone.
FROM app
