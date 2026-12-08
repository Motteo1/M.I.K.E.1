# M.I.K.E. n8n orchestrator image (P4-T01, §1.2 service 4).
#
# n8n (Node.js) with the workflow JSONs baked into the image
# (P4-T07 populates docker/n8n/workflows/; the COPY keeps the build honest
# once they land — see tests/docker/test_docker_artifacts.py, which asserts
# the directory exists and the image layer references it).
#
# §4.8: N8N_ENCRYPTION_KEY and MIKE_AUTOMATION_TOKEN are Docker secrets
# mounted at /run/secrets/ (never compose `environment:` values). The init
# stages them into the process environment — n8n expressions read
# MIKE_AUTOMATION_TOKEN via `$env` — and drops to the image's `node` user.
#
# `/workflows/` is the baked inventory; nothing writes to it at runtime.
#
# The base is the GHCR mirror of the official n8n image. Docker Hub's
# anonymous pull limit (TOOMANYREQUESTS) makes CI flaky; GHCR serves the same
# release and is reachable from GitHub Actions without credentials.
#
# The base is a Docker Hardened Image: it has no `apk`, so the privilege-drop
# helper comes from Alpine's signed APK fetched over HTTPS and unpacked with
# busybox tar (both present in the image). This adds no base-image pull, no
# Docker Hub dependency, and pins the exact helper by checksum.

FROM ghcr.io/n8n-io/n8n:latest

# The base image runs as `node`; the init needs root to read the 0600 secret
# mounts and to install the privilege-drop helper during the build.
USER root
ADD --checksum=sha256:d62ba4b9646f537e8bfcf2d57b46b5c7bb1ec0e6f12013c23a1c1f7fc349f3cb \
    https://dl-cdn.alpinelinux.org/alpine/v3.21/main/x86_64/su-exec-0.2-r3.apk \
    /tmp/su-exec.apk
RUN tar -xzf /tmp/su-exec.apk -C / sbin/su-exec \
    && chmod 755 /sbin/su-exec \
    && rm /tmp/su-exec.apk

COPY docker/n8n/workflows/ /workflows/
COPY docker/services/n8n/entrypoint.sh /mike-entrypoint.sh
RUN chmod 755 /mike-entrypoint.sh

# Configuration via env (non-secret values only); the entrypoint injects
# N8N_ENCRYPTION_KEY and MIKE_AUTOMATION_TOKEN from the Docker secrets.
ENV N8N_USER_FOLDER=/home/node/.n8n \
    N8N_DIAGNOSTICS_ENABLED=false \
    N8N_VERSION_NOTIFICATIONS_ENABLED=false \
    N8N_PERSONALIZATION_ENABLED=false \
    N8N_SECURE_COOKIE=true

# The init starts as root (compose pins user "0:0") so it can read the secret
# mounts, then su-execs to `node` — n8n itself never runs as root.
USER root
ENTRYPOINT ["/mike-entrypoint.sh"]
