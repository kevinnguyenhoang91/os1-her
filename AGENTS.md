# OS1-HER Agent & Contributor Safety Rules

Every rule below is backed by an enforced control in code, git hooks, or CI—not prose alone.

| Rule | Enforced by | Safe command |
|---|---|---|
| Never commit `.env`, `desktop.env`, `*.db`, `*.tgz`, `*.b64`, or live keys | `.gitignore` + `.githooks/pre-commit` (`git config core.hooksPath .githooks`) | `git status -s` |
| Never run tests against remote/production DBs or live `.env` | `services/orchestrator/tests/conftest.py` & `services/voice/tests/conftest.py` abort on non-local hosts or non-temp `OS1_STATE_DIR` | `(cd services/orchestrator && uv run pytest -q)` · `(cd services/voice && uv run pytest -q)` |
| Never deploy or restart live Orgo services accidentally | `scripts/deploy_orgo.py` defaults to `--dry-run` and prints a live-VM hazard warning | `python3 scripts/deploy_orgo.py` (dry-run) · `python3 scripts/deploy_orgo.py --apply` (explicit deploy) |
| Never execute write/message/payment tools without human confirmation & caps | `hermes/plugins/os1_composio/__init__.py` enforces `OS1_MAX_PAYMENT_USD`, explicit `currency` + `amount_cents`/`amount_usd`, `OS1_ALLOWED_RECIPIENTS`, and server-verified one-time `approval_id` (`/os1/approvals/{id}/verify`) | Configure via Connectors (`13`) or `.env` |
| Never expose unauthenticated orchestrator or unsigned Composio webhooks | `services/orchestrator/os1_orchestrator/app.py` fails closed when `OS1_CLIENT_TOKEN` or `COMPOSIO_WEBHOOK_SECRET` is unset | Set both in `.env` |
| Never run unbounded actions on the user's Mac | `apps/desktop/src/main/cuaHost.ts` enforces v3 bounded allowlist (`~/Desktop`, `~/Documents`, `~/Downloads`, no Terminal/Keychain/1Password) + global `Cmd+Shift+Escape` kill switch | Say `"Let me drive"` or press `Cmd+Shift+Escape` |
| Never let a locally run Hermes drive the user's desktop or let Claude Code act on its own | `hermes/profile/config.yaml` sets `agent.disabled_toolsets: [computer_use]` (only `scripts/deploy_orgo.py` clears it, on the Orgo VM); `hermes/plugins/model-providers/claude-acp` forces Claude Code's Manual (`default`) permission mode on every ACP session or fails the request | `scripts/run_local.sh` |
