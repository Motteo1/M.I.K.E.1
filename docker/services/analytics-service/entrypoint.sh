#!/bin/sh
# -- privilege staging (§4.5 hardening · Docker Desktop compatibility) ------
# Docker Desktop's file-share layer presents the per-file §4.8 secret mounts
# as root-owned 0600, unreadable by the §4.5 runtime uid 10001. Compose asks
# for root (user: "0:0" on the shared anchor); this init copies the secret
# files into a runtime-owned staging dir, then drops to uid 10001 via
# setpriv before exec'ing the real command. On a Linux daemon the same flow
# stages a byte-for-byte copy of already-readable secrets — no behavior
# change; the workloads still run as uid 10001, not root.
if [ "$(id -u)" = "0" ]; then
    stage=/run/secrets-priv
    mkdir -p "$stage"
    cp /run/secrets/* "$stage"/ 2>/dev/null || true
    find "$stage" -type f -exec chmod 400 {} +
    chmod 500 "$stage"
    chown -R 10001:10001 "$stage"
    MIKE_SECRETS_DIR="$stage"
    export MIKE_SECRETS_DIR
    exec setpriv --reuid=10001 --regid=10001 --keep-groups "$0"
fi
exec mike keepalive --service analytics_service --interval "${MIKE_KEEPALIVE_INTERVAL:-60}"
