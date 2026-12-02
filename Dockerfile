# syntax=docker/dockerfile:1.7
# Decision service image: docker build -t sc/decision .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 API_PORT=3000 SERVICE_NAME=decision
WORKDIR /app
COPY pyproject.toml ./
COPY app app
COPY engine engine
COPY contracts contracts
RUN pip install --no-cache-dir . && useradd --create-home app
USER app
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=5 \
  CMD ["python", "-c", "import os,urllib.request;urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('API_PORT','3000')+'/api/v1/health',timeout=3)"]
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${API_PORT}"]
