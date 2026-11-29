# OS1 orchestrator (:8787). Built from the repo root by compose.yaml.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH
WORKDIR /app/services/orchestrator
COPY services/orchestrator/pyproject.toml services/orchestrator/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/orchestrator/os1_orchestrator ./os1_orchestrator
RUN useradd -m os1 && mkdir -p /data && chown os1 /data
USER os1
ENV OS1_STATE_DIR=/data
EXPOSE 8787
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8787/health', timeout=2)"
CMD ["uvicorn", "os1_orchestrator.app:app", "--host", "0.0.0.0", "--port", "8787"]
