#!/command/with-contenv sh
# s6 cont-init hook (runs as root after the image's 01-hermes-setup): install the OS1 profile as this
# container's Hermes home. Mirrors hermes/install-profile.sh, except that secrets are not written:
# API_SERVER_KEY, OS1_CLIENT_TOKEN, CLAUDE_CODE_OAUTH_TOKEN, ... come from the container environment,
# and Hermes's own $HERMES_HOME/.env would override them, so it holds only non-secret switches.
set -eu
src=/opt/os1/hermes
home="${HERMES_HOME:-/opt/data}"

mkdir -p "$home/plugins" "$home/workspace"
cp "$src/profile/config.yaml" "$home/config.yaml"
cp "$src/profile/SOUL.md" "$home/SOUL.md"
cp -r "$src/plugins/"* "$home/plugins/"
if [ -n "${FISH_VOICE_1_ID:-}" ]; then
  HERMES_CONFIG="$home/config.yaml" python3 -c 'import os, pathlib
p = pathlib.Path(os.environ["HERMES_CONFIG"])
p.write_text(p.read_text().replace("REPLACE_WITH_FISH_VOICE_1_ID", os.environ["FISH_VOICE_1_ID"]))'
fi
printf 'API_SERVER_ENABLED=true\n' > "$home/.env"
chown -R hermes:hermes "$home/config.yaml" "$home/SOUL.md" "$home/plugins" "$home/workspace" "$home/.env"
chmod 600 "$home/.env"
echo "[os1] installed the OS1 profile into $home"
