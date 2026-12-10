# localhack-kit in a container. Only the kit runs here; Lemonade stays on the host (it needs the Mac's GPU or the
# Ryzen NPU, which a container cannot reach). Use it through compose.yaml: `docker compose up --build`.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /kit

# Dependencies first, so editing code does not reinstall them. WITH_GAIA=1 adds AMD GAIA for agent apps
# (without it, `agent_backend: auto` uses the built-in tool-calling loop).
ARG WITH_GAIA=0
COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements-dev.txt \
 && if [ "$WITH_GAIA" = "1" ]; then pip install amd-gaia; fi

COPY . .

# Not root: a model-driven agent runs tools in here. uid 1000 matches the first user on most Linux hosts, so files
# it writes into the bind-mounted repo (runs/, sandboxes) stay yours; Docker Desktop and colima map ownership anyway.
RUN useradd --create-home --uid 1000 kit && chown -R kit /kit
USER kit

ENV LOCALHACK_HOST=0.0.0.0
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import os, ssl, urllib.request as u; lan = os.environ.get('LOCALHACK_LAN', '').lower() in ('1', 'true', 'yes'); u.urlopen(('https' if lan else 'http') + '://127.0.0.1:8000/api/health', timeout=4, context=ssl._create_unverified_context() if lan else None)"
CMD ["python", "-m", "kit"]
