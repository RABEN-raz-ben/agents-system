FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
# Bookworm LTS updates published after the pinned base (DLA-4941/4946/4951).
RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends --only-upgrade \
        libpam0g=1.5.2-6+deb12u3 libpam-modules=1.5.2-6+deb12u3 \
        libpam-modules-bin=1.5.2-6+deb12u3 libpam-runtime=1.5.2-6+deb12u3 \
        libzstd1=1.5.4+dfsg2-5+deb12u1 zlib1g=1:1.2.13.dfsg-1+deb12u1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --create-home relay && install -d -m 0700 -o relay -g relay /data
COPY backend backend
COPY security security
COPY monitoring monitoring
COPY scripts scripts
COPY agents agents
COPY orchestration orchestration
COPY models models
COPY memory memory
COPY tools tools
COPY integrations integrations
COPY frontend frontend
# Native checkouts can have owner-only permissions (umask 077).
RUN chmod -R a+rX /app
USER relay
CMD ["python", "-m", "uvicorn", "backend.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8780", "--workers", "1", "--limit-concurrency", "64", "--no-access-log", "--no-proxy-headers"]
