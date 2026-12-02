FROM python:3.12-slim AS builder
WORKDIR /build
COPY pyproject.toml ./
RUN python -m pip install --upgrade pip && pip install --no-cache-dir .

FROM python:3.12-slim AS runtime
RUN groupadd --system lutugo && useradd --system --gid lutugo lutugo
WORKDIR /app
COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY app ./app
COPY server.py ./server.py
USER lutugo
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health/live')"
CMD ["gunicorn", "server:app", "-k", "uvicorn.workers.UvicornWorker", "--bind", "0.0.0.0:8000", "--workers", "2"]
