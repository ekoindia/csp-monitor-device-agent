#!/bin/sh
# Starts as root only to make the data folder writable, then drops to the unprivileged "app" user.
# (A web application must not run as root: a bug in it would otherwise own the whole container.)
set -e
if [ "$(id -u)" = "0" ]; then
    for d in /data /app; do
        [ -d "$d" ] && chown -R app:app "$d" 2>/dev/null || true
    done
    exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"
