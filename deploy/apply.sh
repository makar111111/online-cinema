#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
env_file=/etc/online-cinema-portfolio.env
test -r "$env_file" || { echo "Missing server environment file" >&2; exit 1; }

# Give this Compose project its own MinIO credentials on first deployment.
# Values stay in the root-only server environment file and are never printed.
if ! grep -q '^MINIO_ROOT_USER=.' "$env_file" || ! grep -q '^MINIO_ROOT_PASSWORD=.' "$env_file"; then
    minio_user=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
    minio_password=$(python3 -c 'import secrets; print(secrets.token_urlsafe(36))')
    if ! grep -q '^MINIO_ROOT_USER=.' "$env_file"; then
        printf '\nMINIO_ROOT_USER=%s\n' "$minio_user" >> "$env_file"
    fi
    if ! grep -q '^MINIO_ROOT_PASSWORD=.' "$env_file"; then
        printf '\nMINIO_ROOT_PASSWORD=%s\n' "$minio_password" >> "$env_file"
    fi
    chmod 600 "$env_file"
fi

# Do not prune Docker: the server may also host another project.
free_kib=$(df -Pk "$(docker info --format '{{.DockerRootDir}}')" | awk 'NR == 2 {print $4}')
if (( free_kib < 3 * 1024 * 1024 )); then
    echo "At least 3 GiB of free disk space is required before building." >&2
    exit 1
fi

compose=(docker compose --env-file "$env_file" -f compose.aws.yaml)
"${compose[@]}" config --quiet

paused_workers=()
restore_workers() {
    if (( ${#paused_workers[@]} )); then
        docker start "${paused_workers[@]}" >/dev/null || true
    fi
}
trap restore_workers EXIT

available_kib=$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)
minimum_memory_mib=1024
# A running installation already accounts for its own memory in MemAvailable.
# Allow a smaller, but still substantial, reserve for an update of that stack.
if [[ $(docker inspect --format '{{.State.Running}}' cinema-portfolio-api-1 2>/dev/null || true) == true ]]; then
    minimum_memory_mib=768
    if (( available_kib < minimum_memory_mib * 1024 )); then
        background_ids=$("${compose[@]}" ps --status running --quiet worker scheduler)
        if [[ -n "$background_ids" ]]; then
            mapfile -t paused_workers <<< "$background_ids"
            echo "Temporarily stopping this project's background workers to free memory."
            docker stop "${paused_workers[@]}" >/dev/null
            available_kib=$(awk '/MemAvailable:/ {print $2}' /proc/meminfo)
        fi
    fi
fi
if (( available_kib < minimum_memory_mib * 1024 )); then
    echo "At least ${minimum_memory_mib} MiB is required; $((available_kib / 1024)) MiB is available." >&2
    exit 1
fi

COMPOSE_PARALLEL_LIMIT=1 "${compose[@]}" build
COMPOSE_PARALLEL_LIMIT=1 "${compose[@]}" up -d --no-build
paused_workers=()
curl --fail --silent --show-error --retry 45 --retry-all-errors \
    --retry-delay 2 --max-time 5 --output /dev/null http://127.0.0.1:18081/ready
echo "Portfolio application is ready on the local proxy port."
