#!/bin/sh
# -- SSL-cert staging (§4.6 TLS pair · same pattern as docker-proxy) ----------
# The Windows file-sharing layer presents the setup.sh cert bind as root:root
# 0600, unreadable by the caddy user (uid 1000). When launched as root
# (compose `user: "0:0"`), copy the pair into an owned staging dir plus a
# rewritten Caddyfile copy pointing at the staged copies, then drop to uid
# 1000 with su-exec before exec'ing caddy. Launched as the image USER
# (non-root), caddy reads the baked config's literal /etc/caddy/certs/ paths.
if [ "$(id -u)" = "0" ]; then
    stage=/etc/caddy/certs-priv
    mkdir -p "$stage"
    cp /etc/caddy/certs/cert.pem "$stage"/ 2>/dev/null || true
    cp /etc/caddy/certs/key.pem "$stage"/ 2>/dev/null || true
    sed "s#/etc/caddy/certs/#$stage/#g" /etc/caddy/Caddyfile > /etc/caddy/Caddyfile.run
    chown -R 1000:1000 "$stage"
    chown 1000:1000 /etc/caddy/Caddyfile.run
    chmod 400 "$stage"/* 2>/dev/null || true
    chmod 500 "$stage"
    exec su-exec 1000:1000 caddy run --config /etc/caddy/Caddyfile.run --adapter caddyfile
fi
exec caddy run --config /etc/caddy/Caddyfile --adapter caddyfile
