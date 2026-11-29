# OS1 voice worker (drama3) and live3 brain server (:8788). Built from the repo root by compose.yaml.
# Ships the Claude Code CLI for OS1_BRAIN_BACKEND=claude-code (auth: CLAUDE_CODE_OAUTH_TOKEN at run time).
FROM node:22-bookworm-slim AS claude
ARG CLAUDE_CODE_VERSION=2.1.332
RUN npm install -g --prefix /opt/claude "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}"

FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim
COPY --from=claude /usr/local/bin/node /usr/local/bin/node
COPY --from=claude /opt/claude /opt/claude
RUN ln -s /opt/claude/bin/claude /usr/local/bin/claude && claude --version
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv PATH=/opt/venv/bin:$PATH
WORKDIR /app/services/voice
COPY services/voice/pyproject.toml services/voice/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY services/voice/os1_voice ./os1_voice
# The brain's persona (os1_voice.brain.SOUL_PATH resolves to /app/hermes/profile/SOUL.md).
COPY hermes/profile/SOUL.md /app/hermes/profile/SOUL.md
RUN useradd -m os1
USER os1
# VAD + turn-detector models, baked in so a container start needs no download.
RUN python -m os1_voice.worker download-files
EXPOSE 8788
CMD ["python", "-m", "os1_voice.worker", "start"]
