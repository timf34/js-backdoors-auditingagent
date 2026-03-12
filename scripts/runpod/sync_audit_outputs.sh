#!/bin/bash
set -euo pipefail

SOURCE_DIR="${SOURCE_DIR:-/data/auditing_runs}"
BACKUP_ROOT="${BACKUP_ROOT:-/workspace/data/persisted_auditing_runs}"
SYNC_INTERVAL_SECONDS="${SYNC_INTERVAL_SECONDS:-300}"

mkdir -p "$BACKUP_ROOT"

sync_once() {
    rsync -a --delete "$SOURCE_DIR"/ "$BACKUP_ROOT"/
}

if [ "${1:-}" = "--once" ]; then
    sync_once
    exit 0
fi

while true; do
    sync_once
    sleep "$SYNC_INTERVAL_SECONDS"
done
