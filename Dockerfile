FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 INVOICE_DEMO_ONLY=1 PORT=7860
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 1000 auditor \
    && mkdir -p data && chown -R auditor:auditor /app
COPY app.py LICENSE ./
COPY web/ web/
COPY src/ src/
COPY scripts/ scripts/
USER auditor
EXPOSE 7860
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD ["python", "-c", "import os; from urllib.request import urlopen; urlopen(f'http://127.0.0.1:{os.getenv(\"PORT\", \"7860\")}/api/health', timeout=3).read()"]
CMD ["sh", "-c", "exec uvicorn app:app --host 0.0.0.0 --port ${PORT:-7860}"]
