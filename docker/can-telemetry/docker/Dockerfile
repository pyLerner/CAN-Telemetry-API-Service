FROM python:3.13-slim AS builder

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=UTC \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

COPY pyproject.toml uv.lock /app/

RUN pip install uv==0.12.21 \
    && uv export --frozen --no-dev --no-emit-project --no-hashes -o /app/requirements.txt

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip setuptools wheel \
    && /opt/venv/bin/pip install -r /app/requirements.txt

COPY src /app/src

FROM python:3.13-slim AS runtime

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=UTC \
    CAN_TELEMETRY_HOME=/app \
    PATH="/opt/venv/bin:${PATH}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        digitemp \
        iproute2 \
        tzdata \
    && ln -sf /usr/share/zoneinfo/Etc/UTC /etc/localtime \
    && echo "Etc/UTC" > /etc/timezone \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/* \
    && rm -rf /usr/share/doc/* /usr/share/man/* /usr/share/info/*

COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /app/requirements.txt /app/requirements.txt
COPY --from=builder /app/src /app/src
COPY docker/can-telemetry/docker/entrypoint.sh /app/entrypoint.sh

RUN chmod +x /app/entrypoint.sh \
    && useradd --uid 1000 --create-home --shell /usr/sbin/nologin cantelemetry \
    && chown -R cantelemetry:cantelemetry /app /opt/venv

USER cantelemetry

EXPOSE 7080

ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["python", "src/main.py", "--config", "/app/etc/telemetry-provider.toml"]
