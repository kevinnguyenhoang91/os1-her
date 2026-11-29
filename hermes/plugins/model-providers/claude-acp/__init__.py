"""`claude-acp` Hermes model provider: Claude Code over ACP on the local Claude subscription.

Each Hermes request starts a short-lived `claude-agent-acp` session (npm
`@agentclientprotocol/claude-agent-acp`) through the launcher next to this file, which drops
API-key env vars so Claude Code authenticates with the `claude auth login` subscription.

Claude Code's own tools: the session is switched to Claude Code's "default" (Manual) permission
mode, so every write/exec tool asks over ACP, and Hermes cancels ACP permission requests. Real
actions therefore go through Hermes tool calls (and OS1's approval gates), never through Claude
Code acting on its own. The switch fails closed: no session runs in another mode.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from agent.acp_client import ACPClient
from providers import register_provider
from providers.base import ProviderProfile

LAUNCHER = str(Path(__file__).resolve().with_name("claude-agent-acp-subscription"))
COMMAND_ENV_VARS = ("HERMES_CLAUDE_ACP_COMMAND",)
ARGS_ENV_VAR = "HERMES_CLAUDE_ACP_ARGS"
MARKER_BASE_URL = "acp://claude"
# Model ids exactly as claude-agent-acp advertises them in session/new.
MODELS = ("opus", "sonnet", "haiku")
SESSION_MODE = "default"
_MISSING_ADAPTER_MARKER = "claude-agent-acp not found on PATH"


class ClaudeACPClient(ACPClient):
    default_command = LAUNCHER
    default_args = ()
    command_env_vars = COMMAND_ENV_VARS
    args_env_var = ARGS_ENV_VAR
    marker_base_url = MARKER_BASE_URL
    placeholder_model = "claude-acp"
    label = "Claude Code ACP"
    auth_required_hint = "Run `claude auth login` with your Claude Pro/Max account, then retry."

    def early_exit_error(self, stderr_text: str) -> str | None:
        if _MISSING_ADAPTER_MARKER in stderr_text:
            return stderr_text.strip()
        return None

    @contextlib.contextmanager
    def _session(
        self, timeout_seconds: float, *, allow_file_requests: bool = True
    ) -> Iterator[tuple[dict[str, Any], Callable[..., Any]]]:
        with super()._session(timeout_seconds, allow_file_requests=allow_file_requests) as (session, request):
            if (session.get("modes") or {}).get("currentModeId") != SESSION_MODE:
                request("session/set_mode", {"sessionId": session["sessionId"], "modeId": SESSION_MODE})
            yield session, request


class ClaudeACPProfile(ProviderProfile):
    def create_client(self, **client_kwargs: Any) -> ClaudeACPClient:
        return ClaudeACPClient(**client_kwargs)

    def get_model_context_length(self, model: str) -> int | None:
        return 200_000


register_provider(
    ClaudeACPProfile(
        name="claude-acp",
        display_name="Claude Code (ACP)",
        description="Claude Code via claude-agent-acp on your Claude subscription",
        base_url=MARKER_BASE_URL,
        auth_type="external_process",
        process_command=LAUNCHER,
        process_command_env_vars=COMMAND_ENV_VARS,
        process_args_env_var=ARGS_ENV_VAR,
        fallback_models=MODELS,
        default_aux_model="haiku",
        supports_health_check=False,
        supports_model_listing=False,
    )
)
