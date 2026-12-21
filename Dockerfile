# ───────────── Tier 2: application (Django + Gunicorn) ─────────────
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependencies first so this layer is cached until requirements.txt changes
COPY requirements.txt .
RUN pip install -r requirements.txt

# Non-root user; pre-create the dirs that get volumes mounted on them
RUN useradd --create-home --uid 1000 appuser \
 && mkdir -p /app/staticfiles /app/media /app/config \
 && chown -R appuser:appuser /app

COPY --chown=appuser:appuser . .
RUN chmod +x /app/docker-entrypoint.sh

USER appuser
EXPOSE 8000

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "watch_store.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "3", "--threads", "4", \
     "--timeout", "120", \
     "--access-logfile", "-", "--error-logfile", "-"]
