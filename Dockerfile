# syntax=docker/dockerfile:1
FROM python:3.12-slim AS builder
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /build
COPY pyproject.toml README.md ./
COPY rpg_table ./rpg_table
# rpg-kit : roue vendue épinglée par sha256, installée par son chemin exact (jamais résolue par son nom, sans réseau).
COPY vendor/rpg_kit-0.1.1-py3-none-any.whl /vendor/
RUN --mount=type=cache,target=/root/.cache/pip \
    pip wheel --wheel-dir /wheels '.[postgres]' \
    && python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-index --find-links=/wheels 'rpg-table[postgres]' \
    && echo "1cba45d139ae7a4abb571dd66b20755260de1303f5260f0f0e3c799684e835b1  /vendor/rpg_kit-0.1.1-py3-none-any.whl" | sha256sum -c - \
    && /opt/venv/bin/pip install --no-index --no-deps --force-reinstall /vendor/rpg_kit-0.1.1-py3-none-any.whl

FROM python:3.12-slim AS runtime
ARG TABLE_UID=10001
ARG TABLE_GID=10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH TABLE_DATABASE_URL=sqlite:////var/lib/table/table.sqlite \
    TABLE_DEVELOPMENT=false WEB_CONCURRENCY=1 TABLE_BROWSER_DATA_DIR=/var/lib/table
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
RUN test "$TABLE_UID" -gt 0 \
    && test "$TABLE_GID" -gt 0 \
    && (getent group "$TABLE_GID" >/dev/null || groupadd --gid "$TABLE_GID" table) \
    && useradd --create-home --uid "$TABLE_UID" --gid "$TABLE_GID" table \
    && install -d -m 0700 -o "$TABLE_UID" -g "$TABLE_GID" /var/lib/table
USER table
EXPOSE 8000
# Commit déployé, rendu par /healthz (`null` si absent) ; posé par scripts/platform.sh de rpg-platform.
ARG RPG_VERSION=
ENV RPG_VERSION=$RPG_VERSION
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)" || exit 1
CMD ["sh", "-c", "umask 077; exec python -m rpg_table.cli serve --host 0.0.0.0 --port 8000"]
