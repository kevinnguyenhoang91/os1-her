# Hermes gateway (:8642) with the OS1 profile and the claude-acp provider (Claude Code over ACP).
# Built from the repo root by compose.yaml. Hermes data lives in the /opt/data volume; the OS1 profile is
# reinstalled into it on every start by /etc/cont-init.d/012-os1-profile, and secrets come from the
# container environment (compose.yaml), never from the image or the volume.
ARG HERMES_VERSION=v0.23.4
FROM nousresearch/hermes-agent:${HERMES_VERSION}
ARG CLAUDE_AGENT_ACP_VERSION=0.113.0
USER root
RUN npm install -g --prefix /opt/os1-npm "@agentclientprotocol/claude-agent-acp@${CLAUDE_AGENT_ACP_VERSION}" \
    && ln -s /opt/os1-npm/bin/claude-agent-acp /usr/local/bin/claude-agent-acp \
    && claude-agent-acp --version
COPY hermes/profile /opt/os1/hermes/profile
COPY hermes/plugins /opt/os1/hermes/plugins
COPY --chmod=0755 docker/hermes-os1-init.sh /etc/cont-init.d/012-os1-profile
