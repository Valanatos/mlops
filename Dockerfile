FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app HF_HUB_OFFLINE=1 TOKENIZERS_PARALLELISM=false
WORKDIR /app
COPY requirements.lock .
ARG INDEX_URL=https://pypi.org/simple
RUN --mount=type=bind,source=.,target=/src,ro \
    if [ -e /src/.local/wheels/ready ]; then pip install --no-index --find-links=/src/.local/wheels -r requirements.lock; \
    else pip install --no-cache-dir --disable-pip-version-check -i "$INDEX_URL" -r requirements.lock; fi && pip check
COPY config config
COPY nimbus nimbus
COPY ops ops
CMD ["python","-m","uvicorn","nimbus.agent:api","--host","0.0.0.0","--port","8080","--no-access-log"]
