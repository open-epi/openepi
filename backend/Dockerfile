# SPDX-FileCopyrightText: 2026 OpenEPI contributors
# SPDX-License-Identifier: AGPL-3.0-only
# One image for the API and the worker. Runs as an unprivileged user.

FROM python:3.13-slim AS build
RUN pip install --no-cache-dir "uv>=0.11,<0.12"
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Optional extras (comma-separated), e.g. --build-arg OPENEPI_EXTRAS=aws
ARG OPENEPI_EXTRAS=""
RUN extras=""; for e in $(echo "$OPENEPI_EXTRAS" | tr ',' ' '); do extras="$extras --extra $e"; done; \
    uv sync --locked --no-dev --no-install-project $extras
COPY src ./src
RUN extras=""; for e in $(echo "$OPENEPI_EXTRAS" | tr ',' ' '); do extras="$extras --extra $e"; done; \
    uv sync --locked --no-dev --no-editable $extras

FROM python:3.13-slim
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin openepi \
 && install -d -o 10001 -g 10001 -m 0750 /var/lib/openepi/files
WORKDIR /app
COPY --from=build --chown=root:root /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/v1/health', timeout=2).status == 200 else 1)"]
CMD ["openepi", "api"]
