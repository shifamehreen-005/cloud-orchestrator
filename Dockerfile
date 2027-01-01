# The website for everybody, on one small server. Visitors bring their own Gemini key and Google Cloud.
# Nothing private goes in: no key, no .env, no login. See .dockerignore.
#   docker build -t cloud-orchestrator .
#   docker run -p 8080:8080 -e PUBLIC_HOST=localhost cloud-orchestrator
FROM python:3.11-slim

# gcloud and bq. The Python and the gsutil that come with them are left out, because we use neither.
# Newer versions: https://cloud.google.com/sdk/docs/downloads-versioned-archives
ARG GCLOUD=566.0.0
ARG GCLOUD_SHA256=22513f71d7bf3af39ddf046d8b136ab82595859ecfcc6a4a9e7a37d70a183300
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -fsSLo /tmp/gcloud.tar.gz "https://dl.google.com/dl/cloudsdk/channels/rapid/downloads/google-cloud-cli-${GCLOUD}-linux-x86_64.tar.gz" \
    && echo "${GCLOUD_SHA256}  /tmp/gcloud.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/gcloud.tar.gz -C /opt \
        --exclude=google-cloud-sdk/platform/bundledpythonunix --exclude=google-cloud-sdk/platform/gsutil \
    && rm /tmp/gcloud.tar.gz \
    && apt-get purge -y --auto-remove curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN grep -v '^pytest' requirements.txt | pip install --no-cache-dir -r /dev/stdin

COPY orchestrator_core/ orchestrator_core/
COPY cloud_orchestrator/ cloud_orchestrator/
COPY web/ web/

# This user can read the program and change nothing in it.
RUN useradd --create-home visitor
USER visitor

ENV PATH=/opt/google-cloud-sdk/bin:$PATH \
    CLOUDSDK_PYTHON=/usr/local/bin/python3 \
    CLOUDSDK_CORE_DISABLE_PROMPTS=1 \
    CLOUDSDK_CORE_DISABLE_USAGE_REPORTING=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PUBLIC=1

EXPOSE 8080

# One program, because every chat is kept in its memory. The host says which port with PORT.
CMD ["sh", "-c", "exec python -m orchestrator_core.server --host 0.0.0.0 --port ${PORT:-8080}"]
