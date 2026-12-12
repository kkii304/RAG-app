FROM python:3.12-slim

ARG APT_MIRROR=deb.debian.org
ARG PIP_INDEX_URL=https://pypi.org/simple
ARG PIP_TRUSTED_HOST=
ARG NPM_REGISTRY=https://registry.npmjs.org

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    HF_HOME=/data/.huggingface \
    COLLAB_ENABLED=true

RUN if [ "$APT_MIRROR" != "deb.debian.org" ]; then \
        find /etc/apt -type f \( -name '*.list' -o -name '*.sources' \) \
          -exec sed -i \
            -e "s|deb.debian.org|$APT_MIRROR|g" \
            -e "s|security.debian.org|$APT_MIRROR|g" {} +; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        nodejs \
        npm \
        tesseract-ocr \
        tesseract-ocr-chi-sim \
        tesseract-ocr-eng \
        p7zip-full \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN if [ -n "$PIP_TRUSTED_HOST" ]; then \
        pip install --no-cache-dir \
          --index-url "$PIP_INDEX_URL" \
          --trusted-host "$PIP_TRUSTED_HOST" \
          -r requirements.txt; \
    else \
        pip install --no-cache-dir \
          --index-url "$PIP_INDEX_URL" \
          -r requirements.txt; \
    fi

COPY . .
RUN cd collab \
    && npm config set registry "$NPM_REGISTRY" \
    && npm ci --omit=dev

VOLUME ["/data"]
EXPOSE 8000 8090

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; port=os.getenv('PORT','8000'); urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=3)"

CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=*"]

