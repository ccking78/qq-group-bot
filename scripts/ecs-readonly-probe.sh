#!/bin/sh
# Read-only local output; no env, credentials, nginx config, or database content.
set -eu
printf '\nUTC: '
date -u '+%Y-%m-%dT%H:%M:%SZ'
uname -sr
printf '\nMemory (MiB)\n'
free -m
printf '\nRoot disk (MiB)\n'
df -Pm /
if command -v vmstat >/dev/null 2>&1; then
    printf '\nShort memory/CPU sample\n'
    vmstat 1 5
fi
if command -v docker >/dev/null 2>&1; then
    printf '\nDocker server version\n'
    docker version --format '{{.Server.Version}}'
    printf '\nCompose version\n'
    docker compose version
    printf '\nContainer resource snapshot\n'
    docker stats --no-stream --format '{{.Name}} | {{.MemUsage}} | {{.CPUPerc}} | {{.PIDs}}'
fi
