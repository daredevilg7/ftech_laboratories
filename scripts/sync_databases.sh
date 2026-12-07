#!/bin/sh
# Refresh host copies using SQLite online snapshots produced by the services.

set -eu
cd /snapshots
exec 9>>.sync.lock
/bin/busybox flock -n 9 || exit 0

refresh() (
    name=$1
    target=$name.db
    pending=$(mktemp ".${target}.XXXXXX") || exit 1
    trap 'rm -f "$pending"' EXIT

    if ! timeout 8 /bin/busybox wget -q -O "$pending" \
        --header='Host: localhost' --header='X-Lab-UI: 1' \
        "http://web:8000/bridge/$name/internal/v1/database/snapshot"; then
        echo "Could not fetch $target" >&2
        exit 1
    fi

    signature=$(head -c 16 "$pending" | od -An -tx1 | tr -d ' \n')
    if [ "$signature" != 53514c69746520666f726d6174203300 ]; then
        echo "Invalid SQLite snapshot for $target" >&2
        exit 1
    fi

    for suffix in -wal -shm -journal; do
        if [ -e "$target$suffix" ]; then
            echo "Close local SQLite connections to $target before replacing it" >&2
            exit 1
        fi
    done

    chmod 644 "$pending" && /bin/busybox fsync "$pending" && mv -f "$pending" "$target" || exit 1
    printf '%s Updated %s\n' "$(date -Iseconds)" "$target"
)

failed=0
for name in accounts ledger transfers; do
    refresh "$name" || failed=1
done
exit "$failed"
