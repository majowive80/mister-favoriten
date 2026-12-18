# MiSTer-Favoriten für das Synology-NAS. Nur die Python-Standardbibliothek, es gibt keine Pakete zu installieren.
FROM python:3.13-slim

ENV TZ=Europe/Berlin \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    MISTER_ROOT=/mister \
    MISTER_DATA=/data \
    MISTER_BIND=0.0.0.0

WORKDIR /app
COPY . /app

EXPOSE 5055
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5055/healthz', timeout=4)"

CMD ["python", "-B", "mister_fav.py", "ui", "--no-browser"]
