#!/usr/bin/env bash
# Run the whole OS1 stack on this machine, no Orgo VM:
#   Hermes gateway (:8642, Claude Code over ACP on your Claude subscription), orchestrator (:8787),
#   voice worker, live3 brain server (:8788, only when OS1_VOICE_ENGINE=live3), and the desktop app.
# Usage: scripts/run_local.sh [--no-desktop | --desktop-only]
#   --desktop-only: just the desktop app, against services already running (e.g. `docker compose up`).
# Logs: $OS1_STATE_DIR/logs (default ~/.os1/logs). Ctrl-C stops everything this script started.
set -euo pipefail
cd "$(dirname "$0")/.."
root="$PWD"

desktop=1 services=1
for arg in "$@"; do
  case "$arg" in
    --no-desktop) desktop=0 ;;
    --desktop-only) services=0 ;;
    *) echo "usage: $0 [--no-desktop | --desktop-only]" >&2; exit 2 ;;
  esac
done
(( desktop || services )) || { echo "--no-desktop and --desktop-only together start nothing" >&2; exit 2; }

die() { echo "ERROR: $*" >&2; exit 1; }

[[ -f .env ]] || die "missing .env (cp .env.example .env, then fill it in)"
# Read, not exported: the Python services load .env themselves, Hermes gets only its profile .env
# (hermes/install-profile.sh), and the desktop app gets just its two settings below.
. ./.env

run_desktop() {
  export OS1_ORCHESTRATOR_URL="${OS1_ORCHESTRATOR_URL:-http://127.0.0.1:8787}" OS1_CLIENT_TOKEN
  [[ -d node_modules ]] || npm install
  node -e "require('electron')" >/dev/null 2>&1 || node node_modules/electron/install.js
  npm run dev
}

if (( ! services )); then
  [[ -n "${OS1_CLIENT_TOKEN:-}" ]] || die "OS1_CLIENT_TOKEN is empty in .env (e.g. openssl rand -hex 32)"
  curl -fsS -o /dev/null "${OS1_ORCHESTRATOR_URL:-http://127.0.0.1:8787}/health" \
    || die "no orchestrator at ${OS1_ORCHESTRATOR_URL:-http://127.0.0.1:8787} (start it: docker compose up -d, or this script without --desktop-only)"
  run_desktop
  exit
fi

for bin in hermes uv npm claude claude-agent-acp; do
  command -v "$bin" >/dev/null || die "$bin not found on PATH$([[ $bin == claude-agent-acp ]] && echo ' (npm install -g @agentclientprotocol/claude-agent-acp)')"
done
claude auth status >/dev/null 2>&1 || die "Claude Code is not signed in: run 'claude auth login' (Claude Pro/Max subscription)"
[[ -n "${OS1_CLIENT_TOKEN:-}" ]] || die "OS1_CLIENT_TOKEN is empty in .env (e.g. openssl rand -hex 32)"
hermes_key="${HERMES_API_KEY:-}"
(( ${#hermes_key} >= 16 )) || die "HERMES_API_KEY is missing or shorter than 16 chars in .env (Hermes refuses it; e.g. openssl rand -hex 32)"
for var in LIVEKIT_URL LIVEKIT_API_KEY LIVEKIT_API_SECRET FISH_API_KEY; do
  [[ -n "${!var:-}" ]] || die "$var is empty in .env (the voice worker needs LiveKit Cloud + Fish Audio)"
done
if [[ "${OS1_BRAIN_BACKEND:-api}" == api && -z "${ANTHROPIC_API_KEY:-}" ]]; then
  die "voice brain uses the Anthropic API (OS1_BRAIN_BACKEND=api) but ANTHROPIC_API_KEY is empty; set OS1_BRAIN_BACKEND=claude-code to use your subscription"
fi
if [[ "${OS1_VOICE_ENGINE:-drama3}" == live3 && -z "${OS1_BRAIN_TOKEN:-}" ]]; then
  die "OS1_VOICE_ENGINE=live3 needs OS1_BRAIN_TOKEN in .env (openssl rand -hex 32); the brain refuses requests without it"
fi

# Refreshed every start so the profile .env tracks .env (OS1_CLIENT_TOKEN, HERMES_API_KEY, Composio, caps).
hermes_root="${HERMES_HOME:-$HOME/.hermes}"  # `hermes -p samantha` resolves $HERMES_HOME/profiles/samantha
HERMES_HOME_ROOT="$hermes_root" ./hermes/install-profile.sh >/dev/null

state="${OS1_STATE_DIR:-$HOME/.os1}"
logs="$state/logs"
# Hermes's working directory (its file/terminal tools and Claude Code ACP sessions start here; the gateway's
# default is $HOME): a dedicated folder, never the repo (.env) or your home.
workspace="$state/hermes-workspace"
mkdir -p "$logs" "$workspace"

pids=()
cleanup() {
  trap - EXIT INT TERM
  for pid in "${pids[@]}"; do kill "$pid" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM

start() {  # start <name> <dir> <cmd...>
  local name="$1" dir="$2"; shift 2
  (cd "$dir" && exec "$@") >"$logs/$name.log" 2>&1 &
  pids+=("$!")
  echo "started $name (pid $!, log $logs/$name.log)"
}

wait_http() {  # wait_http <name> <url>
  for _ in $(seq 1 60); do
    curl -fsS -o /dev/null "$2" 2>/dev/null && return 0
    sleep 1
  done
  die "$1 did not come up at $2 (see $logs/$1.log)"
}

start hermes "$workspace" env MESSAGING_CWD="$workspace" hermes -p samantha gateway run
start orchestrator "$root/services/orchestrator" uv run uvicorn os1_orchestrator.app:app --host 127.0.0.1 --port 8787
wait_http orchestrator http://127.0.0.1:8787/health
wait_http hermes "${HERMES_API_URL:-http://127.0.0.1:8642}/health"

(cd services/voice && uv run python -m os1_voice.worker download-files) >"$logs/voice-download.log" 2>&1 \
  || die "voice model download failed (see $logs/voice-download.log)"
start voice "$root/services/voice" uv run python -m os1_voice.worker start
if [[ "${OS1_VOICE_ENGINE:-drama3}" == live3 ]]; then
  start brain "$root/services/voice" uv run uvicorn os1_voice.brain_server:app --host 127.0.0.1 --port 8788
  echo "live3: Fish needs public HTTPS for the brain, e.g. cloudflared tunnel --url http://127.0.0.1:8788," \
    "then python3 scripts/fish_live3_agent.py <that https url>"
fi

if (( desktop )); then
  run_desktop
else
  echo "OS1 is running (Ctrl-C to stop)."
  wait -n || true
  die "a service exited (see $logs)"
fi
