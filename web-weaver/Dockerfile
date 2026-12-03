FROM python:3.12-alpine

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    WEB_WEAVER_ROOT=/app \
    WEB_WEAVER_STATE_DIR=/data/state \
    KEY_KEEP_HOME=/data/vault \
    XDG_CONFIG_HOME=/data/config

RUN apk add --no-cache git ca-certificates

COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY registry/ ./registry/
COPY schemas/ ./schemas/
COPY templates/ ./templates/

RUN pip install --no-cache-dir . \
    && mkdir -p /data/state /data/vault /data/config \
    && adduser -D -H webweaver \
    && chown -R webweaver:webweaver /app /data

USER webweaver

EXPOSE 8780

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8780/healthz', timeout=2).read()" || exit 1

CMD ["web-weaver", "ui", "--host", "0.0.0.0", "--port", "8780"]
