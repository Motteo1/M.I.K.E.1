# M.I.K.E. Caddy reverse proxy + static UI (§1.2 services 1–2).
#
# Multi-stage: build the React/Vite SPA with bun (ui/bun.lock), then serve
# the static bundle with Caddy, which also terminates TLS (self-signed certs
# are provisioned by setup.sh, P4-T04) and proxies /api/* to the gateway.

FROM oven/bun:1-slim AS ui-build
WORKDIR /ui
COPY ui/package.json ui/bun.lock ./
RUN bun install --frozen-lockfile
COPY ui/ ./
# Vite build → /ui/dist (build must produce static output and exit).
RUN bun run build

FROM caddy:2-alpine
# Upstream-refresh note (P5-T01 daemon-host rehearsal): the current
# caddy:2-alpine no longer ships the `caddy` user (passwd entry) its
# older tags created; create it explicitly so the uid resolves (uid 1000).
RUN addgroup -S caddy 2>/dev/null || true \
	&& adduser -S -H -u 1000 -G caddy caddy 2>/dev/null || true
# su-exec: the compose service starts us as root (the Windows file-share
# layer presents the §4.6 TLS cert bind root:root 0600); the entrypoint
# stages the certs then drops to uid 1000 before exec'ing caddy.
RUN apk add --no-cache su-exec
# Caddyfile + static bundle + root-launch staged-entry wrapper
COPY docker/services/ui-caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=ui-build /ui/dist /srv/ui
COPY docker/services/ui-caddy/entrypoint.sh /usr/local/bin/mike-caddy-entry
RUN chmod 555 /usr/local/bin/mike-caddy-entry

# Non-root default per the §1.2/§4.5 platform convention (caddy, uid 1000).
# Compose overrides to root solely so the entrypoint can stage the root:0600
# Windows-presented §4.6 cert bind — it re-drops to this uid before exec.
USER caddy
EXPOSE 8443
ENTRYPOINT ["/usr/local/bin/mike-caddy-entry"]
CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
