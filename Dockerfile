# mimem as a local web app: `docker compose up`, then open http://localhost:8000.
#
# What is in the image, and why each piece is here (docs/PLAN-app.md, G2 and G6):
#   * mimem with the epub, web and mcp extras, installed from uv.lock.
#   * ffmpeg, so speech is encoded as MP3.
#   * Piper and one English voice, so speech works with no network after the build. The voice
#     is fetched here, at build time, from a pinned URL with a checked SHA-256 -- never at run
#     time (PiperEngine's docstring forbids silent downloads).
#   * Node and the Claude Code CLI, so stage 6 can run on a Claude subscription through
#     `--provider claude-code`. No API key is read or needed anywhere.
#
# Nothing is installed with apt. Every download comes from PyPI, nodejs.org, npm or GitHub with
# a pinned version, which keeps the build reproducible and lets it work on networks that only
# allow the common package registries.
#
# Behind a TLS-inspecting proxy, pass its CA certificate (used for the build only):
#   docker build --secret id=ca,src=/path/to/proxy-ca.crt .

FROM python:3.13-slim

# Set by BuildKit to amd64 or arm64; picks the matching Node download.
ARG TARGETARCH
ARG NODE_VERSION=22.24.0
ARG NODE_SHA256_AMD64=d97f6cf3dcda8aac8401ffc168b0e6b6debb387a10816752e40e4bc88de33fa2
ARG NODE_SHA256_ARM64=2c80687029b236cb3db838be270e061391b6cee0bf32ac9aa303a3f15c405152
ARG CLAUDE_CODE_VERSION=2.1.353
# ffmpeg 7.0.2 with libmp3lame, as a static binary inside a PyPI wheel (amd64 and arm64).
ARG IMAGEIO_FFMPEG_VERSION=0.7.0
ARG UV_VERSION=0.11.32
# Piper is installed beside mimem, not as a project extra: it brings onnxruntime and numpy,
# which the CI matrix and a plain install have no use for.
ARG PIPER_TTS_VERSION=1.9.2
# The voice is the 2023 Piper release asset on GitHub. Its .onnx/.json pair is the same model
# piper-tts 1.9 loads; checked by hand by synthesising a sentence with it.
ARG PIPER_VOICE_URL=https://github.com/rhasspy/piper/releases/download/v0.0.2/voice-en-us-lessac-medium.tar.gz
ARG PIPER_VOICE_SHA256=d45ca50084c0558eb9581cd7d26938043bc8853513da47c63b94d95a2367a5c9

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/mimem-venv

COPY docker/with-build-ca.sh docker/fetch.py /opt/build/

# Tools: uv, ffmpeg, Node, Claude Code.
RUN --mount=type=secret,id=ca,required=false \
    /opt/build/with-build-ca.sh sh -eu -c ' \
      pip install "uv==${UV_VERSION}"; \
      pip install --target /opt/ffmpeg "imageio-ffmpeg==${IMAGEIO_FFMPEG_VERSION}"; \
      ln -s /opt/ffmpeg/imageio_ffmpeg/binaries/ffmpeg-linux-* /usr/local/bin/ffmpeg; \
      ffmpeg -hide_banner -encoders | grep -q libmp3lame; \
      case "${TARGETARCH:-amd64}" in \
        amd64) arch=x64;   sha=${NODE_SHA256_AMD64} ;; \
        arm64) arch=arm64; sha=${NODE_SHA256_ARM64} ;; \
        *) echo "unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
      esac; \
      python /opt/build/fetch.py \
        "https://nodejs.org/dist/v${NODE_VERSION}/node-v${NODE_VERSION}-linux-${arch}.tar.xz" \
        "$sha" /opt; \
      ln -s "/opt/node-v${NODE_VERSION}-linux-${arch}" /opt/node; \
      export PATH=/opt/node/bin:$PATH; \
      npm install -g --no-fund --no-audit --no-update-notifier \
        "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"; \
      npm cache clean --force; \
      claude --version'

# The Piper voice.
RUN --mount=type=secret,id=ca,required=false \
    /opt/build/with-build-ca.sh python /opt/build/fetch.py \
      "${PIPER_VOICE_URL}" "${PIPER_VOICE_SHA256}" /opt/piper-voices \
    && test -f /opt/piper-voices/en-us-lessac-medium.onnx

WORKDIR /app

# Dependencies first, from the lock file, so a code change does not reinstall them.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN --mount=type=secret,id=ca,required=false \
    /opt/build/with-build-ca.sh uv sync --locked --no-dev --no-install-project \
      --extra epub --extra web --extra mcp

COPY src ./src
COPY profiles ./profiles
COPY listener.example.yaml ./
RUN --mount=type=secret,id=ca,required=false \
    /opt/build/with-build-ca.sh sh -eu -c ' \
      uv sync --locked --no-dev --extra epub --extra web --extra mcp; \
      uv pip install --python /opt/mimem-venv/bin/python "piper-tts==${PIPER_TTS_VERSION}"; \
      /opt/mimem-venv/bin/piper --help >/dev/null'

# An ordinary user. The data volume and Claude's login state live under its home.
RUN useradd --create-home --uid 1000 mimem \
    && mkdir -p /data && chown mimem:mimem /data
USER mimem

ENV PATH=/opt/mimem-venv/bin:/opt/node/bin:$PATH \
    MIMEM_DATA=/data \
    MIMEM_ENGINE=piper \
    MIMEM_PIPER_VOICE=/opt/piper-voices/en-us-lessac-medium.onnx \
    DISABLE_AUTOUPDATER=1

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status != 200)"]

CMD ["mimem", "serve", "--host", "0.0.0.0", "--port", "8000", "--data", "/data"]
