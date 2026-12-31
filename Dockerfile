FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 INVOICE_DEMO_ONLY=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && useradd --create-home --uid 10001 auditor \
    && mkdir -p data && chown auditor data
COPY app.py LICENSE ./
COPY .streamlit/config.toml .streamlit/config.toml
COPY src/ src/
COPY scripts/ scripts/
USER auditor
EXPOSE 8501
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8501/_stcore/health', timeout=3).read()"]
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501"]
