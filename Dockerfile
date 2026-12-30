# Build React assets
FROM node:20-slim AS frontend-builder
WORKDIR /app
COPY frontend/package*.json ./frontend/
RUN cd frontend && npm ci
COPY frontend ./frontend
RUN cd frontend && npm run build

# Final Python app
FROM python:3.11-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
# CPU-only torch: the default PyPI wheel bundles ~3 GB of CUDA libraries.
# sentence-transformers (legacy) only needs CPU inference here.
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Copy built React assets to staticfiles for Django to collect
COPY --from=frontend-builder /app/backend/static/frontend /app/backend/static/frontend

RUN mkdir -p backend/media backend/chroma_db backend/staticfiles
RUN sed -i 's/\r$//' docker-entrypoint.sh && chmod +x docker-entrypoint.sh
EXPOSE 8000
ENTRYPOINT ["/app/docker-entrypoint.sh"]
RUN DEBUG=True python backend/manage.py collectstatic --noinput
CMD ["gunicorn", "--chdir", "backend", "privai_django.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "1", "--threads", "2", "--timeout", "600"]
