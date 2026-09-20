# M.I.K.E. n8n orchestrator image (P4-T01, §1.2 service 4).
#
# n8n (Node.js) with the 11 workflow JSONs baked into the image
# (P4-T07 populates docker/n8n/workflows/; the COPY keeps the build honest
# once they land — see tests/docker/test_docker_artifacts.py, which asserts
# the directory exists and the image layer references it).
#
# §4.8: N8N_ENCRYPTION_KEY is a Docker secret (mounted at /run/secrets/),
# never a compose `environment:` value.

FROM n8nio/n8n:latest

# Workflows baked at build time ( Enhancement 10 / §1.2 service 4 ).
COPY docker/n8n/workflows/ /workflows/

# Configuration via env (non-secret values only); N8N_ENCRYPTION_KEY is
# injected at runtime from the Docker secret by compose (P4-T02).
ENV N8N_USER_FOLDER=/home/node/.n8n \
    N8N_DIAGNOSTICS_ENABLED=false \
    N8N_VERSION_NOTIFICATIONS_ENABLED=false \
    N8N_PERSONALIZATION_ENABLED=false \
    N8N_SECURE_COOKIE=true

# Workflow JSONs are read-only inputs.
USER node
