FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64 AS execution-base

# Operator-provisioned once. The execution broker runs the installed image by ID
# with pulls disabled and a clean, networkless workspace for every command.
RUN apt-get -o Acquire::Retries=3 update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        chromium fonts-liberation nodejs npm eslint node-typescript poppler-utils \
    && rm -rf /var/lib/apt/lists/*

# Apply the same reviewed Bookworm LTS security floors as the workbench image.
RUN set -eu; \
    patch_floors='libpam0g=1.5.2-6+deb12u3 libpam-modules=1.5.2-6+deb12u3 \
        libpam-modules-bin=1.5.2-6+deb12u3 libpam-runtime=1.5.2-6+deb12u3 \
        libzstd1=1.5.4+dfsg2-5+deb12u1 zlib1g=1:1.2.13.dfsg-1+deb12u1 \
        libpoppler126=22.12.0-2+deb12u3 poppler-utils=22.12.0-2+deb12u3'; \
    set --; \
    for floor in $patch_floors; do set -- "$@" "${floor%%=*}"; done; \
    apt-get -o Acquire::Retries=3 update --error-on=any; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade --no-remove "$@"; \
    for floor in $patch_floors; do \
        package=${floor%%=*}; minimum=${floor#*=}; \
        status=$(dpkg-query -W -f='${db:Status-Status} ${Version}' "$package"); \
        if [ "${status%% *}" != installed ] || ! dpkg --compare-versions "${status#* }" ge "$minimum"; then \
            echo "Required Debian patch missing: $package requires $minimum or later ($status)" >&2; \
            exit 1; \
        fi; \
    done; \
    rm -rf /var/lib/apt/lists/*

COPY infrastructure/pip-bootstrap.txt /tmp/relay-pip-bootstrap.txt
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt python -m pip install --disable-pip-version-check --no-cache-dir --upgrade -r /tmp/relay-pip-bootstrap.txt \
    && rm /tmp/relay-pip-bootstrap.txt

ENV HOME=/tmp PATH=/usr/local/bin:/usr/bin:/bin PYTHONUNBUFFERED=1
USER 65532:65532

# The registered full-checkout lanes for Relay itself require Git and the locked
# Python dependencies before the networkless job starts.
FROM execution-base AS relay-checks
USER root
RUN apt-get -o Acquire::Retries=3 update --error-on=any \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /tmp/relay-checks-requirements.txt
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt python -m pip install --no-cache-dir -r /tmp/relay-checks-requirements.txt \
    && python -m pip check && rm /tmp/relay-checks-requirements.txt
USER 65532:65532

FROM execution-base AS execution
