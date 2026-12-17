# Sentinel: production image. Secrets come from the environment at run time, never baked in.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PORT=8000 APP_ENV=prod SENTINEL_DB=/data/sentinel.db DATA_CACHE_DIR=/data/cache
WORKDIR /srv
COPY core ./core
COPY requirements.txt .
RUN pip install --no-cache-dir ./core -r requirements.txt
COPY app ./app
RUN useradd --create-home --uid 10001 sentinel && mkdir -p /data && chown sentinel /data
USER sentinel
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health').status==200 else 1)"
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips=127.0.0.1"]
