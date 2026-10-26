# M.I.K.E. Docker Proxy API (§1.2 service 14, §3.13).
#
# The ONLY container that talks to the host Docker daemon (via the mounted
# /var/run/docker.sock). Policy (allowlist, registry lock, one-time approval
# tokens) lives in services/docker_proxy; this image is the execution shell.
FROM mike-base:local

# docker SDK for RealDockerExecutor (the base image ships the rest).
# Temporarily root: the base image switches to uid 10001, so pip installs into
# the shared venv must run before that (mirrors the base-image install phase).
USER 0:0
RUN uv pip install --python /app/.venv/bin/python "docker>=7.1,<8"
USER 10001:10001

COPY docker/services/docker-proxy/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
