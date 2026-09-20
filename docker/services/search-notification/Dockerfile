# M.I.K.E. search-notification (§1.2). Shared hardened base (uid 10001, tini, locked deps);
# entrypoint validated by tests/docker/test_docker_artifacts.py.
FROM mike-base:local

COPY docker/services/search-notification/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
