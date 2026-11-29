# Run OS1 locally (no Orgo, no Anthropic API key)

Everything runs on your machine. Hermes, Samantha's background agent, thinks with Claude Code on your
Claude Pro/Max subscription. Voice goes through LiveKit Cloud and Fish Audio.

Two ways to run the services: directly on your machine (sections 1–5), or in containers with Docker
Compose ([section 7](#7-run-the-services-in-containers-docker-compose)). The desktop app runs on your
machine either way.

## 1. Install the tools

| Tool | Install / check |
|---|---|
| Node.js 22+ | `node -v` |
| uv (Python 3.12+) | `uv --version` |
| Hermes Agent | `hermes --version` |
| Claude Code, signed in | `claude auth login`, then `claude auth status` shows `"loggedIn": true` |
| Claude Code's ACP adapter | `npm install -g @agentclientprotocol/claude-agent-acp` |

## 2. Get the accounts

- **Required:** [LiveKit Cloud](https://cloud.livekit.io) (URL, API key, secret) and [Fish Audio](https://fish.audio) (API key).
- **Strongly recommended:** TypeSafe (`TYPESAFE_API_KEY`, for Jev). Without it Samantha only chats: spoken
  requests are never handed to Hermes as background work.
- **Optional:** Composio (connectors and inbox), Fish voice IDs (otherwise Fish's default voice).

## 3. Clone and configure

```bash
git clone https://github.com/nickvasilescu/os1-her.git && cd os1-her
git config core.hooksPath .githooks   # blocks committing .env and other secrets
npm install
cp .env.example .env
```

Fill in `.env`. This is the minimum:

```bash
OS1_CLIENT_TOKEN=          # openssl rand -hex 32
HERMES_API_KEY=            # openssl rand -hex 32  (Hermes rejects anything under 16 chars)
LIVEKIT_URL=wss://<project>.livekit.cloud
LIVEKIT_API_KEY=
LIVEKIT_API_SECRET=
FISH_API_KEY=
OS1_BRAIN_BACKEND=claude-code   # voice brain on your subscription; `api` needs ANTHROPIC_API_KEY
TYPESAFE_API_KEY=               # recommended, see above
```

Leave `ORGO_API_KEY` / `ORGO_COMPUTER_ID` empty.

## 4. Start

```bash
scripts/run_local.sh               # services + desktop app
scripts/run_local.sh --no-desktop  # services only
```

The script checks the tools and keys above. It refreshes the `samantha` Hermes profile from the repo
and `.env`, then starts the services:

| Service | Address | Log |
|---|---|---|
| Hermes gateway | `127.0.0.1:8642` | `~/.os1/logs/hermes.log` |
| Orchestrator | `127.0.0.1:8787` | `~/.os1/logs/orchestrator.log` |
| Voice worker | connects out to LiveKit | `~/.os1/logs/voice.log` |
| Desktop app | Electron window | terminal |

The first start is slow: Hermes prepares its runtime, and the voice worker downloads its models. Ctrl-C
stops everything.

## 5. Check it works

```bash
curl -s http://127.0.0.1:8787/health   # orchestrator
curl -s http://127.0.0.1:8642/health   # Hermes

# One Hermes turn through Claude Code (takes several seconds)
source .env
curl -s http://127.0.0.1:8642/v1/chat/completions \
  -H "Authorization: Bearer $HERMES_API_KEY" -H 'Content-Type: application/json' \
  -d '{"model":"samantha-voice","messages":[{"role":"user","content":"Reply with exactly: pong"}]}'
```

The orchestrator returns `"ok": true`. Hermes's health returns `"status": "ok"`, and the chat reply's
`content` is `pong`. In the desktop app, onboarding starts with the Operator's voice.

## 6. Optional features

| Feature | Default locally | Section |
|---|---|---|
| Spoken requests handed to Hermes | off without Jev | [6.1](#61-jev-spoken-requests-to-hermes) |
| Connectors (13), Spatial Inbox, Composio triggers | off | [6.2](#62-composio-connectors-and-triggers) |
| live3 voice engine (Fish Live 3) | off (`drama3`) | [6.3](#63-live3-voice-engine) |
| Her Computer (10) | offline | [6.4](#64-her-computer-10) |
| Your Computer (09) | macOS only | needs `cua-driver` on macOS |

After any `.env` change, restart `scripts/run_local.sh`: the services read `.env` only at startup.

### 6.1 Jev: spoken requests to Hermes

Set `TYPESAFE_API_KEY`. Jev decides, every turn, whether you are chatting or asking for work. Without it
every turn is chat, and Hermes only receives the onboarding memory seed, the end-of-call transcript and
"forget" requests. The orchestrator's UI director then also falls back to fixed rules.

### 6.2 Composio: connectors and triggers

**Connectors.** Set `COMPOSIO_API_KEY` (use a separate Composio dev project), restart, then connect Gmail
from the Connectors screen (13). The account is created for the user `OS1_SESSION_KEY` (default
`agent:samantha:voice:primary`); triggers must use the same user ID.

**Create a trigger.** Each trigger watches one event on one user's account:

```bash
. ./.env
curl -s -X POST https://backend.composio.dev/api/v3.1/trigger_instances/GMAIL_NEW_GMAIL_MESSAGE/upsert \
  -H "x-api-key: $COMPOSIO_API_KEY" -H 'Content-Type: application/json' \
  -d "{\"user_id\": \"$OS1_SESSION_KEY\"}"
```

`composio triggers info <SLUG>` shows other triggers' required settings (Calendar and others).

**Receive events. Option 1, no public URL (development):** the Composio CLI forwards events to the
orchestrator, signed like production, while the command runs.

```bash
curl -fsSL https://composio.dev/install | sh && composio login
# .env: COMPOSIO_WEBHOOK_SECRET=<openssl rand -hex 32>, then restart scripts/run_local.sh
set -a; . ./.env; set +a        # the CLI signs with COMPOSIO_WEBHOOK_SECRET from its environment
composio dev triggers listen --forward "http://127.0.0.1:8787/os1/webhooks/composio"
```

**Option 2, always on, through a public URL:**

```bash
cloudflared tunnel --url http://127.0.0.1:8787      # prints https://<random>.trycloudflare.com

curl -s -X POST https://backend.composio.dev/api/v3.1/webhook_subscriptions \
  -H "x-api-key: $COMPOSIO_API_KEY" -H 'Content-Type: application/json' \
  -d '{"webhook_url":"https://<random>.trycloudflare.com/os1/webhooks/composio",
       "enabled_events":["composio.trigger.message"],"version":"V3"}' | jq '{id, secret}'
```

- Put the returned `secret` in `.env` as `COMPOSIO_WEBHOOK_SECRET` and restart.
- A project has one subscription. If one exists you get 409; update it with
  `PATCH /api/v3.1/webhook_subscriptions/{id}`.
- A quick-tunnel URL changes whenever `cloudflared` restarts; update the subscription then, or use a named
  Cloudflare tunnel or an ngrok static domain.
- The tunnel exposes the whole orchestrator. Every route except `/health` and this webhook needs
  `OS1_CLIENT_TOKEN`, and the webhook needs the signature. Never set `OS1_ALLOW_UNSIGNED_WEBHOOKS=1`
  while a tunnel is up.

**Check it.** Send yourself an email. `orchestrator.log` shows `POST /os1/webhooks/composio` with 200
(401 = signature rejected: `COMPOSIO_WEBHOOK_SECRET` doesn't match the subscription or CLI secret, or the
delivery is older than 5 minutes). Samantha then logs it quietly (low urgency), mentions it at the next
greeting (medium), or asks "Sorry — can I interrupt?" (high). Composio retries of the same delivery are
acknowledged once and not repeated; other project events (e.g. connection expiry) are acknowledged and
ignored.

### 6.3 live3 voice engine

Fish Live 3 handles listening, turn-taking and the voice, and calls the brain server (`:8788`) for every
reply. Fish only calls public HTTPS URLs. First-run onboarding still happens in the drama3 LiveKit room,
so keep the LiveKit keys; once you're onboarded, every new session goes straight to Fish.

**1. `.env`**

```bash
OS1_VOICE_ENGINE=live3
# openssl rand -hex 32. Fish sends it to the brain; without it the brain refuses every request (503)
OS1_BRAIN_TOKEN=
# the voice the Fish agent speaks with
FISH_VOICE_1_ID=
# recommended for live3, needs ANTHROPIC_API_KEY (see latency below)
OS1_BRAIN_BACKEND=api
```

The brain also requires `OS1_CLIENT_TOKEN` for the app's session polling, and `run_local.sh` won't start
live3 without `OS1_BRAIN_TOKEN`.

**2. Start** `scripts/run_local.sh`. It also starts the brain on `127.0.0.1:8788`; check with
`curl -s http://127.0.0.1:8788/health`.

**3. Tunnel** (second terminal, keep it open):

```bash
cloudflared tunnel --url http://127.0.0.1:8788     # prints https://<random>.trycloudflare.com
```

**4. Register the Fish agent:**

```bash
python3 scripts/fish_live3_agent.py https://<random>.trycloudflare.com
```

The first run creates the `os1-samantha-live3` agent. Every run points it at `<url>/v1` with
`OS1_BRAIN_TOKEN`, publishes it, and writes `FISH_AGENT_ID` and `BRAIN_PUBLIC_URL` into `.env`.

**5. Restart `scripts/run_local.sh`** (leave `cloudflared` running). Until then the orchestrator doesn't
know the agent, and starting a session fails with "live3 needs FISH_AGENT_ID".

**6. Check it** the way Fish calls the brain:

```bash
. ./.env
curl -N "$BRAIN_PUBLIC_URL/v1/chat/completions" -H "Authorization: Bearer $OS1_BRAIN_TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"session_id":"test","messages":[{"role":"user","content":"Hi, are you there?"}]}'
```

You should see streamed `data: {...chat.completion.chunk...}` lines ending in `[DONE]`. During calls,
`~/.os1/logs/brain.log` shows `brain ttft … ms` for each reply.

- **Latency:** Fish aims for the first word in under 800 ms, with a 10 s cap per reply and one retry; three
  failed replies end the call. `OS1_BRAIN_BACKEND=claude-code` measured about 1.4 s to the first word,
  which fits the cap but misses the target. Use `api` for snappy live3.
- **The quick-tunnel URL changes** whenever `cloudflared` restarts: rerun step 4, then restart
  `run_local.sh`. A named Cloudflare tunnel or an ngrok static domain keeps the URL fixed.

### 6.4 Her Computer (10)

**Locally this screen is watch-only.** Hermes's `computer_use` is off on your machine, so Samantha doesn't
work on the desktop shown here; you can use it yourself. The "While you were away" log beside it fills in
either way. For a computer Samantha uses herself, see option B.

**Option A: a desktop container (tested).** Xfce plus TigerVNC with a password, behind websockify
([`docker/her-desktop.Dockerfile`](../docker/her-desktop.Dockerfile)):

```bash
docker build -t os1-her-desktop -f docker/her-desktop.Dockerfile docker     # ~5 min the first time
docker run -d --name os1-her-desktop --restart unless-stopped --shm-size=256m \
  -p 127.0.0.1:6080:6080 -e VNC_PASSWORD="$(openssl rand -hex 4)" os1-her-desktop
docker inspect os1-her-desktop --format '{{range .Config.Env}}{{println .}}{{end}}' | grep VNC_PASSWORD
```

Add to `.env` and restart `run_local.sh`:

```bash
OS1_VNC_UPSTREAM_WS=ws://127.0.0.1:6080/websockify
OS1_VNC_PASSWORD=<the VNC_PASSWORD above>
```

`curl -s http://127.0.0.1:8787/health` now shows `"her_computer": true`. In the app say "show me your
computer": the screen opens read-only, and "Take control" lets you use it with your mouse and keyboard.

- VNC passwords count only their first 8 characters. The real protection is the `127.0.0.1` port binding
  plus `OS1_CLIENT_TOKEN`; never publish port 6080 on `0.0.0.0`.
- Any other websockify/noVNC endpoint works too (leave `OS1_VNC_PASSWORD` empty if it has none). Don't
  point it at your own desktop session: with the orchestrator tunnelled (6.2), only `OS1_CLIENT_TOKEN`
  would guard your screen.

**Option B: a computer Samantha uses (advanced, untested).** Hermes can give the profile its own Bot
Desktop (Xvnc + Xfce) that `computer_use` drives, inside Hermes's Docker sandbox, so it never touches your
real screen. `run_local.sh` rewrites the profile config on every start, so make these changes in
`hermes/profile/config.yaml` in your checkout:

```yaml
terminal:
  backend: docker
  docker_image: nousresearch/hermes-sandbox:desktop   # ships Xvnc, Xfce, Chromium, cua-driver
bot_desktop:
  placement: terminal
agent:
  disabled_toolsets: []        # turns computer_use back on
```

- Hermes's terminal and file tools also move into the container.
- Her Computer (10) can't show this screen yet: its VNC socket stays inside the container. View it in
  Hermes Desktop ("Bots → samantha → Screen").
- Never use `placement: gateway` (a Bot Desktop on your host): if that screen stops, `computer_use` falls
  back to your real display.
- This deliberately lifts the `computer_use` rule in [`AGENTS.md`](../AGENTS.md) for your machine.

## 7. Run the services in containers (Docker Compose)

[`compose.yaml`](../compose.yaml) runs Hermes, the orchestrator and the voice worker in containers, plus
the live3 brain and the Her Computer desktop as opt-in profiles. You need Docker with Compose v2, Node.js
22+ (desktop app) and Claude Code on the host only to create a token. Hermes, uv and `claude-agent-acp`
don't need installing: the images carry them.

**1. Claude token.** Containers can't use your `claude auth login`. Create a long-lived subscription
token once:

```bash
claude setup-token
```

**2. `.env`:** as in section 3, plus:

```bash
# the token from step 1
CLAUDE_CODE_OAUTH_TOKEN=
```

Keep comments on their own lines: Compose reads `KEY=   # note` as the value `# note`. `.env.example` is
laid out that way. Container addresses (`http://hermes:8642`, `http://orchestrator:8787`) are set in
`compose.yaml` and override the `127.0.0.1` URLs in `.env`.

**3. Start:**

```bash
docker compose up -d --build --wait     # first build ~10 min (Hermes image, voice models)
scripts/run_local.sh --desktop-only     # the desktop app, against the containers
```

| Service | Address on your machine | Logs |
|---|---|---|
| hermes | `127.0.0.1:8642` | `docker compose logs hermes`; agent log: `docker compose exec hermes tail -f /opt/data/logs/agent.log` |
| orchestrator | `127.0.0.1:8787` | `docker compose logs -f orchestrator` |
| voice | none (connects out to LiveKit) | `docker compose logs -f voice` |
| brain (profile `live3`) | `127.0.0.1:8788` | `docker compose logs -f brain` |
| her-desktop (profile `her-desktop`) | none (only the orchestrator reaches it) | `docker compose logs her-desktop` |

Check it with the commands in section 5; they hit the same addresses.

**Optional features in containers**

- **Apply `.env` changes** with `docker compose up -d`: it recreates the containers whose settings changed.
- **Jev, Composio (6.1, 6.2):** same `.env` keys. The Composio CLI forwards to the same
  `http://127.0.0.1:8787/os1/webhooks/composio`, and a tunnel points at `http://127.0.0.1:8787`.
- **live3 (6.3):** set the same `.env` keys, then start with `COMPOSE_PROFILES=live3 docker compose up -d`.
  Run `cloudflared tunnel --url http://127.0.0.1:8788` on your machine. After `fish_live3_agent.py`, run
  `docker compose up -d` instead of restarting `run_local.sh`.
- **Her Computer (6.4, option A):** set only `OS1_VNC_PASSWORD` (not `OS1_VNC_UPSTREAM_WS`) and start with
  `COMPOSE_PROFILES=her-desktop docker compose up -d`. The desktop is built from
  `docker/her-desktop.Dockerfile` and has no published port. Option B isn't available in containers.
- **Several profiles:** `COMPOSE_PROFILES=live3,her-desktop`.

**Data.** Hermes's memory and sessions live in the `os1_hermes-data` volume, the orchestrator's ledger
and profile in `os1_os1-state`. `docker compose down` keeps them; `docker compose down -v` deletes them,
and Samantha forgets everything.

**What the containers isolate.**

- Claude Code in the Hermes container gets only `CLAUDE_CODE_OAUTH_TOKEN`, no OS1, Composio or Fish
  secrets. Hermes's tools work inside the container (`/opt/data/workspace`), never on your files.
- The orchestrator never receives the Claude token. The voice and brain containers get the whole `.env`,
  as they do outside containers.
- Every published port is bound to `127.0.0.1`.

**Upgrading Hermes:** set `HERMES_VERSION` in `docker/hermes.Dockerfile` (default `v0.23.4`, the version
this setup was tested with), then `docker compose up -d --build`.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `claude-agent-acp not found` | `npm install -g @agentclientprotocol/claude-agent-acp`, and check that npm's global bin is on `PATH` |
| `Claude Code is not signed in` / ACP auth error | `claude auth login` with your Pro/Max account |
| `HERMES_API_KEY is missing or shorter than 16 chars` | `openssl rand -hex 32` |
| `a service exited` | read the newest file in `~/.os1/logs`; the voice worker exits when LiveKit values are missing or wrong |
| Hermes replies take 5–20 s | expected: every Hermes request starts a fresh Claude Code session |
| Hermes errors after heavy use | Claude plan usage limit reached; wait for the reset or use a Max plan |
| Samantha says she "lost her train of thought" | the voice brain failed; see `voice.log`. With `OS1_BRAIN_BACKEND=claude-code`, run `claude -p hi` to test the CLI |
| Composio webhook returns 401 | wrong `COMPOSIO_WEBHOOK_SECRET`, or a stale/replayed delivery; see 6.2 "Check it" |
| live3: brain answers 503 | `OS1_BRAIN_TOKEN` or `OS1_CLIENT_TOKEN` is empty in `.env` |
| live3 session fails: "live3 needs FISH_AGENT_ID" | run step 4 of 6.3, then restart `run_local.sh` |
| live3 call drops after a few replies | the tunnel URL changed or the brain is too slow; see 6.3 |
| Her Computer shows "isn't connected" | `OS1_VNC_UPSTREAM_WS` unset, or `docker ps` doesn't show `os1-her-desktop` |
| Her Computer: "VNC authentication failed" | `OS1_VNC_PASSWORD` doesn't match the container's `VNC_PASSWORD` |
| Compose: "set CLAUDE_CODE_OAUTH_TOKEN in .env" | run `claude setup-token` (section 7) |
| Compose: a setting looks like `# …` inside a container | a comment sits on the same line as an empty value in `.env`; move it to its own line |

## Safety

- Claude Code gets an allowlisted environment: no API keys, no OS1, Composio, LiveKit or Fish secrets.
- It runs in its Manual permission mode, so its own write and exec tools are refused. Real actions go
  through Hermes tools and OS1's approval prompts.
- Hermes works in `~/.os1/hermes-workspace`, not in your home folder or this repo.
- Your `~/.claude` hooks and plugins still load in Hermes's Claude Code sessions. To keep Samantha
  separate, point `CLAUDE_CONFIG_DIR` at a dedicated folder and run `claude auth login` there.
