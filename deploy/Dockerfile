# ddi-checker image. Build from the repo root (the build context is the repo):
#   docker build -f deploy/Dockerfile --build-arg DDI_VERSION=$(git rev-parse --short HEAD) -t ddi-checker:local .
# The interaction table, the V4 and V5 data packs and the keys are NOT in the image. Mount them:
#   docker run --rm -p 127.0.0.1:18100:18100 --user "$(id -u):$(id -g)" \
#     -v /path/table.ddipack:/srv/ddi/table.ddipack:ro -v /path/table.ddipack.sha256:/srv/ddi/table.ddipack.sha256:ro \
#     -v /path/v4data.ddipack:/srv/ddi/v4data.ddipack:ro -v /path/v4data.ddipack.sha256:/srv/ddi/v4data.ddipack.sha256:ro \
#     -v /path/v5data.ddipack:/srv/ddi/v5data.ddipack:ro -v /path/v5data.ddipack.sha256:/srv/ddi/v5data.ddipack.sha256:ro \
#     -v /path/keys.json:/srv/ddi/keys.json:ro ddi-checker:local
# (keys.json must be mode 0600 and readable by the uid the container runs as; without --user that is uid 10001.)
# The service binds 0.0.0.0 INSIDE the container only (DDI_IN_CONTAINER=1); publish the port on 127.0.0.1 or behind
# your own TLS proxy, never raw on a public interface. Swap the table = start the container with another file.
ARG BASE=python:3.12-slim
FROM ${BASE}
ARG DDI_VERSION=unknown
ENV DDI_IN_CONTAINER=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DDI_STATE_DIR=/tmp/ddi-state
# The reviewed content of the three data files. A release with other data sets these again (-e).
ENV DDI_TABLE_CONTENT_SHA256=0e9527955ff3d4d3f261b19cfc24d56891544b1e78834a963c51d00b2a8c9371 \
    DDI_V4_PACK=/srv/ddi/v4data.ddipack \
    DDI_V4_CONTENT_SHA256=9fbb403a223ba0996d4fb054f62a6fba0e95d956596b49d59ebd9413cde456c3 \
    DDI_V5_PACK=/srv/ddi/v5data.ddipack \
    DDI_V5_CONTENT_SHA256=d90ca35e17b0db403f2c8f466840ccfbab63e41a569707b10c2b46e568150c00
RUN useradd --system --uid 10001 --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin ddi \
 && mkdir -p /app /srv/ddi
WORKDIR /app
COPY resolver/ /app/resolver/
COPY engine/ /app/engine/
COPY api/ /app/api/
COPY ddipack/ /app/ddipack/
COPY scripts/run.sh /app/scripts/run.sh
RUN echo "${DDI_VERSION}" > /app/VERSION && chmod 755 /app/scripts/run.sh
USER 10001:10001
EXPOSE 18100
STOPSIGNAL SIGTERM
ENTRYPOINT ["/app/scripts/run.sh"]
CMD ["--table", "/srv/ddi/table.ddipack", "--keys", "/srv/ddi/keys.json", "--host", "0.0.0.0", "--port", "18100"]
