#!/bin/bash
set -eu
# Desktop's Windows CLI can operate on a Windows checkout during WSL integration startup.
if [[ "$PWD" == /mnt/?/* ]] && ! command -v docker.exe >/dev/null && command -v powershell.exe >/dev/null; then
    localapp=$(powershell.exe -NoProfile -Command '[Environment]::GetFolderPath("LocalApplicationData")' | tr -d '\r')
    export PATH="$PATH:$(wslpath -u "$localapp")/Programs/DockerDesktop/resources/bin"
fi
if [ -S /var/run/docker.sock ] && command -v docker >/dev/null; then docker=docker
elif command -v docker.exe >/dev/null && [[ "$PWD" == /mnt/?/* ]]; then
    docker=docker.exe
    export WSLENV="COMPOSE_PROFILES:CONFIG:MOCK:BUILD_TAG:RUN_ID:GIT_REV:CONCURRENCY:WEIGHTS/p:APP_PORT:TRACE_PORT:LLM_BASE_URL:LLM_MODEL:PHOENIX:INDEX_URL:${WSLENV:-}"
else docker=docker; fi
exec "$docker" compose --env-file "$ENV_FILE" -p "$PROJECT" -f compose.yaml -f gpu.yaml "$@"
