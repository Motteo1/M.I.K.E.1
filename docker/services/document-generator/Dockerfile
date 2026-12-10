# M.I.K.E. document-generator (§1.2). Shared hardened base (uid 10001, tini, locked deps);
# entrypoint validated by tests/docker/test_docker_artifacts.py.
FROM mike-base:local

# WeasyPrint (§3.7 PDF export) draws text through Pango and needs one font. The
# slim base carries neither, so `_render_pdf` raised
# "OSError: cannot load library 'libgobject-2.0-0'" and every PDF request was a
# 500. Pango and PangoFT2 pull glib (libgobject) and fontconfig as hard
# dependencies, so only these four names are needed. This is the only image
# that imports weasyprint (services/document_generator/service.py:282).
USER root
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz-subset0 \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
USER 10001:10001

COPY docker/services/document-generator/entrypoint.sh /usr/local/bin/entrypoint.sh
ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/entrypoint.sh"]
