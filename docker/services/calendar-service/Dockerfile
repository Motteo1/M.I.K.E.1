# M.I.K.E. calendar-service (§1.2). Shared hardened base (uid 10001, tini, locked deps);
# entrypoint validated by tests/docker/test_docker_artifacts.py.
FROM mike-base:local

COPY docker/services/calendar-service/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
