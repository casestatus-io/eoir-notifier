##### Python base #####

FROM python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS python-base

RUN apt-get update \
  && apt-get upgrade -y \
  && apt-get install -y --no-install-recommends tini \
  && apt-get autoremove -y \
  && apt-get clean -y \
  && rm -rf /root/.cache /var/lib/apt/lists/* /var/cache/apt/* \
  && mkdir -p /workspace/app

COPY --from=ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af /uv /uvx /bin/

##### Frontend build #####

FROM node:26.14.0-trixie-slim@sha256:0266f6c9d930c7e62881a56f737231ea23fc02b0e96703da0784a09032f71389 AS frontend

WORKDIR /workspace/app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci
COPY frontend/ ./
# writes frontend/dist
RUN npm run build

##### Python build #####

FROM python-base AS builder

ENV UV_LINK_MODE=copy \
  UV_COMPILE_BYTECODE=1 \
  UV_PYTHON_DOWNLOADS=never \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONUNBUFFERED=1

WORKDIR /workspace/app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
  uv sync --no-dev --frozen --no-install-project --no-editable
COPY src/ ./src/
RUN --mount=type=cache,target=/root/.cache/uv \
  uv sync --no-dev --frozen --no-editable

##### Run image #####

FROM python-base AS runner

ARG GIT_COMMIT=""

ENV PATH="/workspace/app/.venv/bin:$PATH" \
  PYTHONDONTWRITEBYTECODE=1 \
  PYTHONUNBUFFERED=1 \
  PYTHONFAULTHANDLER=1 \
  LANG=C.UTF-8 \
  LC_ALL=C.UTF-8 \
  MALLOC_ARENA_MAX=2 \
  GIT_COMMIT=${GIT_COMMIT} \
  HOST=0.0.0.0 \
  PORT=8000 \
  CONFIG_PATH=/workspace/app/config.toml \
  DATABASE_PATH=/workspace/app/data/eoir-notifier.sqlite \
  STATIC_DIR=/workspace/app/static

RUN addgroup --system --gid 65532 nonroot \
  && adduser --no-create-home --system --uid 65532 nonroot

WORKDIR /workspace/app

COPY --from=builder /workspace/app/.venv .venv
COPY --from=frontend /workspace/app/frontend/dist ./static

# the only writable path; mount a volume here
RUN mkdir -p /workspace/app/data && chown nonroot:nonroot /workspace/app/data

USER nonroot
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
ENTRYPOINT ["tini", "--"]
CMD ["eoir-notifier", "serve"]
