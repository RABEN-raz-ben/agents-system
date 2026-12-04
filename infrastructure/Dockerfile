FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
# Bookworm LTS patch floors (DLA-4941/4946/4951). Signed mirrors may supersede these revisions.
RUN set -eu; \
    patch_floors='libpam0g=1.5.2-6+deb12u3 libpam-modules=1.5.2-6+deb12u3 \
        libpam-modules-bin=1.5.2-6+deb12u3 libpam-runtime=1.5.2-6+deb12u3 \
        libzstd1=1.5.4+dfsg2-5+deb12u1 zlib1g=1:1.2.13.dfsg-1+deb12u1'; \
    set --; \
    for floor in $patch_floors; do set -- "$@" "${floor%%=*}"; done; \
    apt-get -o Acquire::Retries=3 update --error-on=any; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends tzdata; \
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
WORKDIR /app
COPY infrastructure/pip-bootstrap.txt .
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt python -m pip install --disable-pip-version-check --no-cache-dir --upgrade -r pip-bootstrap.txt
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca,target=/etc/ssl/certs/ca-certificates.crt \
    PIP_CERT=/etc/ssl/certs/ca-certificates.crt pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --create-home relay && install -d -m 0700 -o relay -g relay /data
COPY strategy_contract.py .
COPY relay_cluster relay_cluster
COPY lab lab
COPY backend backend
COPY security security
COPY monitoring monitoring
COPY scripts scripts
COPY agents agents
COPY automation automation
COPY orchestration orchestration
COPY execution execution
COPY models models
COPY memory memory
COPY tools tools
COPY engineering_skills engineering_skills
COPY integrations integrations
COPY frontend frontend
# Native checkouts can have owner-only permissions (umask 077).
RUN chmod -R a+rX /app
USER relay
CMD ["python", "-m", "uvicorn", "backend.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8780", "--workers", "1", "--limit-concurrency", "64", "--no-access-log", "--no-proxy-headers"]
