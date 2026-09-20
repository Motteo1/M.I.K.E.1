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
# Caddyfile + static bundle
COPY docker/services/ui-caddy/Caddyfile /etc/caddy/Caddyfile
COPY --from=ui-build /ui/dist /srv/ui

# Non-root, matching the platform convention (caddy image ships the `caddy`
# user; uid is not 10001 because the official image manages it).
USER caddy

EXPOSE 8443
ENTRYPOINT ["caddy"]
CMD ["run", "--config", "/etc/caddy/Caddyfile", "--adapter", "caddyfile"]
