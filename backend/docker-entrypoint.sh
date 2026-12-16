#!/bin/sh
set -eu
mkdir -p /data/media
if [ ! -e /data/media/.mediaflow-owned-10001 ]; then
  chown -R 10001:10001 /data/media
  touch /data/media/.mediaflow-owned-10001
  chown 10001:10001 /data/media/.mediaflow-owned-10001
fi
exec gosu 10001:10001 "$@"
