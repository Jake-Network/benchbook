# The image docs/assets/demo.tape is recorded in: vhs (with its ttyd, Chromium and ffmpeg) plus uv, Python, pytest
# and benchbook installed from this checkout. Build it from the repository root; the commands are in demo.tape.
#
# VERSION stands in for the version hatch-vcs reads from git, since .git is not in the build context.
FROM ghcr.io/charmbracelet/vhs:v2.0.0@sha256:7aeb3b71e4bb872e0177b6945a622c252ee9ced46b7a0007ede1b96c557799ca

COPY --from=ghcr.io/astral-sh/uv:0.9.26 /uv /usr/local/bin/uv

# Postgres (the embedded one benchbook starts) does not run as root. uid 1000 so the GIF written to the mounted
# checkout belongs to the usual first user.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 demo \
    && install -d -o demo -m 700 /run/user/1000

ARG VERSION=0.1.2.dev0
ENV SETUPTOOLS_SCM_PRETEND_VERSION=${VERSION} \
    UV_PYTHON=3.13 UV_PYTHON_INSTALL_DIR=/opt/python UV_PROJECT_ENVIRONMENT=/opt/benchbook \
    UV_LINK_MODE=copy UV_NO_CACHE=1 XDG_RUNTIME_DIR=/run/user/1000 \
    PATH=/opt/benchbook/bin:${PATH}
COPY . /opt/src
# the dependencies uv.lock pins, benchbook itself as a regular (not editable) install, and pytest for the demo's check
RUN cd /opt/src && uv sync --frozen --no-dev --no-editable \
    && uv pip install --python /opt/benchbook/bin/python pytest \
    && rm -rf /opt/src && chown -R demo /opt/benchbook

USER demo
