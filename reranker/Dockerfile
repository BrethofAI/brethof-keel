# Keel's reranker: CPU only, the model mounted read-only at /model (weights never live in an image).
FROM docker.io/library/python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server.py .
RUN useradd --uid 10001 --user-group --no-create-home --shell /usr/sbin/nologin app
USER app
ENV PYTHONDONTWRITEBYTECODE=1
EXPOSE 8710
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8710", "--workers", "1"]
