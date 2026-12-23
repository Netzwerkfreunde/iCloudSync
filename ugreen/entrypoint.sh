#!/bin/sh
# Gives /config to the NAS user set as PUID/PGID and continues as that user.
set -eu

if [ "$(id -u)" = 0 ]; then
    : "${PUID:=1000}" "${PGID:=10}"
    if [ "$PUID" = 0 ]; then
        echo "PUID=0 is not supported: iCloud Sync does not run as root." >&2
        exit 1
    fi
    # Only when needed: the folder can hold many files
    if [ "$(stat -c %u:%g /config)" != "$PUID:$PGID" ]; then
        chown -R "$PUID:$PGID" /config
    fi
    export HOME=/config
    exec setpriv --reuid "$PUID" --regid "$PGID" --clear-groups --no-new-privs \
        python /app/ugreen/server.py
fi
exec python /app/ugreen/server.py
