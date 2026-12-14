# LAN party seat registration: gunicorn + PostgreSQL (see docker-compose.yml)
# Built from the repository root: docker build -f docker/Dockerfile .
# (docker/Dockerfile.dockerignore says what stays out of the build context)
# pinned by digest (Dependabot proposes updates); rebuilt with every release
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

COPY requirements.txt ./
COPY docker/requirements-docker.txt ./docker/
RUN pip install -r docker/requirements-docker.txt

COPY lanparty ./lanparty

# run unprivileged; custom themes are mounted at /data/themes, saved layout
# templates live in the volume at /data/layout-templates
RUN useradd --system --uid 10001 --no-create-home --home-dir /app lanparty \
    && mkdir -p /data/themes /data/layout-templates && chown -R lanparty /data
USER lanparty

# number of gunicorn worker processes (gunicorn reads WEB_CONCURRENCY)
ENV WEB_CONCURRENCY=4 \
    THEMES_DIR=/data/themes \
    LAYOUT_TEMPLATES_DIR=/data/layout-templates

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/info', timeout=4)"]

CMD ["gunicorn", "--bind", "0.0.0.0:8000", "--no-control-socket", "lanparty:create_app()"]
