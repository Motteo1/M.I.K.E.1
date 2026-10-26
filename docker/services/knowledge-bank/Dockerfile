# M.I.K.E. knowledge-bank (§1.2). Shared hardened base (uid 10001, tini, locked deps);
# entrypoint validated by tests/docker/test_docker_artifacts.py.
FROM mike-base:local

# Chroma's default ONNX embedding function resolves its model path from
# Path.home() at import time and downloads on first query. Seed it into
# /mike (uid 10001's real home) at build time and pin HOME so first-query
# semantic search works offline (P5-T02 core-4). The archive ships in the
# build context and is sha256-verified by seed_onnx_model.py before use.
ENV HOME=/mike
COPY docker/services/knowledge-bank/seed_onnx_model.py /tmp/seed_onnx_model.py
COPY docker/services/knowledge-bank/onnx-models.tar.gz /tmp/seed-onnx/onnx-models.tar.gz
RUN python /tmp/seed_onnx_model.py

COPY docker/services/knowledge-bank/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
