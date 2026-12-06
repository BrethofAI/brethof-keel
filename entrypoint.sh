#!/bin/bash
# Start Postgres on the mounted data folder (made on first start), then Keel's door. Postgres listens only
# inside the container; the door is the only way in. Either process ending ends the container, loudly.
set -euo pipefail
mkdir -p "$PGDATA" /data/door && chown -R postgres:postgres "$PGDATA" && chmod 700 "$PGDATA"
# both users (postgres, keel) must be able to pass through /data, whoever owns a bind-mounted folder (found by Estate
# on mind 2026-11-29: initdb failed with "could not access /data/pg: Permission denied")
chmod 711 /data
# the door runs as its own unprivileged user (Estate 2026-11-29); its small state lives in /data/door
[ -f /data/door.sqlite ] && mv /data/door.sqlite* /data/door/ 2>/dev/null || true
[ -f /data/door_capture.log ] && mv /data/door_capture.log /data/door/ 2>/dev/null || true
chown -R keel:keel /data/door
if [ ! -s "$PGDATA/PG_VERSION" ]; then
  echo "[keel] first start: making the database"
  su postgres -c "initdb -D '$PGDATA' --auth-local=trust --auth-host=trust -E UTF8 >/dev/null"
  NEW=1
fi
touch /data/postgres.log && chown postgres:postgres /data/postgres.log
su postgres -c "pg_ctl -D '$PGDATA' -o \"-c listen_addresses=127.0.0.1 -c shared_buffers=${KEEL_SHARED_BUFFERS:-1GB} -c maintenance_work_mem=1GB\" -w -l /data/postgres.log start"
if [ "${NEW:-0}" = 1 ]; then
  su postgres -c "psql -q -c \"CREATE ROLE keel LOGIN SUPERUSER\" -c \"CREATE DATABASE keel OWNER keel\""
fi
trap 'su postgres -c "pg_ctl -D $PGDATA -m fast stop"' TERM INT
# --proxy-headers: behind a tunnel the sign-in pages must name the public address, not the container's own
setpriv --reuid=keel --regid=keel --clear-groups uvicorn keel.server:app --host 0.0.0.0 --port 8700 --workers 1 --proxy-headers --forwarded-allow-ips "*" &
wait -n
echo "[keel] a process ended; stopping" >&2
su postgres -c "pg_ctl -D $PGDATA -m fast stop" || true
exit 1
