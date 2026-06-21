# App server image. Uses a stable Python base (not the host's 3.14) so all wheels
# (asyncpg, redis) install cleanly.
FROM python:3.12-slim

WORKDIR /app

# Install deps first for better layer caching.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# App code, frontend, and dataset scripts. The dataset itself (data/dataset.csv)
# is NOT baked into the image -- it is mounted at runtime from the host via a
# volume (see docker-compose.yml), so you can swap datasets without rebuilding.
COPY app/ app/
COPY public/ public/
COPY scripts/ scripts/

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
