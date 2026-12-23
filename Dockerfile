##### Python base #####

FROM python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a AS python-base

RUN apt-get update \
  && apt-get upgrade -y \
  && apt-get install -y --no-install-recommends tini \
  && apt-get autoremove -y \
  && apt-get clean -y \
  && rm -rf /root/.cache /var/lib/apt/lists/* /var/cache/apt/* \
  && mkdir -p /workspace/app

COPY --from=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f /uv /uvx /bin/

##### Frontend build #####

FROM node:26.15.1-trixie-slim@sha256:733cc443cf6497f7bbaa3e522c0367f36a806b53713eae68cbc28bfbc5e8849b AS frontend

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
