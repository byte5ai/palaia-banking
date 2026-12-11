# palaia add-on: finance (byte5ai/palaia-finance, palaia ADR-008).
#
# One container with the MCP server (streamable HTTP on :8940/mcp, health on
# :8940/healthz). See README.md for the settings and the runtime posture the
# add-on supervisor applies (read-only root filesystem, /data volume, /tmp
# tmpfs, uid 1000, docker's init as PID 1).
#
# Build context: the repository root.
#
# The base image is pinned by tag and digest. To refresh it, resolve the
# digest again (e.g. `docker buildx imagetools inspect python:3.13-slim-trixie`)
# and update tag and digest together. The digest is the multi-arch index, so
# the same lines build for linux/amd64 and linux/arm64. Both stages use the
# same image, so the virtual environment fits the runtime's Python.
FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS build

# uv installs exactly the versions in uv.lock; it stays in this stage.
RUN pip install --no-cache-dir uv==0.13.6

WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
ENV UV_PROJECT_ENVIRONMENT=/opt/palaia-finance \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13.18-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7

COPY --from=build /opt/palaia-finance /opt/palaia-finance

# /data is the add-on's named volume. Docker fills a new, empty named volume
# from this directory, ownership included, so it must exist and belong to
# uid/gid 1000. The portfolio's database lives there (portfolio.sqlite3).
RUN mkdir -p /data \
 && chown 1000:1000 /data \
 && chmod 0700 /data

# The root filesystem is read-only at runtime; bytecode was compiled at build.
ENV PATH=/opt/palaia-finance/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp/home

USER 1000:1000
WORKDIR /tmp

VOLUME ["/data"]
EXPOSE 8940

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8940/healthz', timeout=4).status == 200 else 1)"]

ENTRYPOINT ["palaia-finance"]
