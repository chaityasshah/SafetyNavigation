# syntax=docker/dockerfile:1
FROM node:24-bookworm-slim AS web
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts frontend/playwright.config.ts ./
COPY frontend/src ./src
COPY frontend/tests ./tests
COPY frontend/public ./public
RUN npm run build

FROM python:3.14-slim-bookworm AS api
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock README.md .python-version ./
COPY src ./src
RUN uv sync --locked --no-dev --extra api --no-editable --no-python-downloads
COPY --from=web /build/frontend/dist /app/frontend/dist
COPY LICENSE DATA_LICENSE.md THIRD_PARTY_NOTICES.md ATTRIBUTION.md /app/notices/
COPY licenses /app/notices/licenses/
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin safetynav
ENV PATH="/opt/venv/bin:$PATH" \
    SAFETYNAV_ROOT="/runtime-data" \
    SAFETYNAV_FRONTEND_DIST="/app/frontend/dist" \
    SAFETYNAV_PUBLIC_RELEASE_DIR="/public-release"
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import json, urllib.request; r=json.load(urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)); assert r['status']=='ready' and 'vesu-expanded' in r['ready_areas']"]
CMD ["python", "-m", "uvicorn", "safetynavigation.api.production:create_production_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
