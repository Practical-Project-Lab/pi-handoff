# pi (badlogic/pi-mono coding agent) with the pi-handoff extension.
#   docker build -t pi-handoff .
FROM node:22-bookworm-slim

ARG PI_VERSION=0.73.1
# tools pi's bash usually reaches for, plus git usable on host-owned mounts
RUN apt-get update \
 && apt-get install -y --no-install-recommends git ripgrep fd-find jq curl ca-certificates python3 \
 && ln -s /usr/bin/fdfind /usr/local/bin/fd \
 && git config --system --add safe.directory '*' \
 && rm -rf /var/lib/apt/lists/*
RUN npm install -g @mariozechner/pi-coding-agent@${PI_VERSION} && npm cache clean --force

COPY extension /opt/pi-handoff/extension

# `/login` OAuth callback (ChatGPT / Claude) must be reachable through the published port
ENV PI_OAUTH_CALLBACK_HOST=0.0.0.0
ENTRYPOINT ["pi", "-e", "/opt/pi-handoff/extension/index.ts"]
