# COGNIQ container image.
#   docker build -t cogniq .
#   docker run -p 8000:8000 -e SECRET_KEY=... cogniq
# (docker-compose.yml wires this to PostgreSQL - preferred for real use.)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# Toolchains for the languages students can write code in. Add Java with:
#   docker build --build-arg INSTALL_JAVA=1 -t cogniq .
ARG INSTALL_JAVA=0
RUN apt-get update \
 && apt-get install -y --no-install-recommends gcc g++ libc6-dev nodejs \
 && if [ "$INSTALL_JAVA" = "1" ]; then apt-get install -y --no-install-recommends default-jdk-headless; fi \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt psycopg2-binary

COPY backend backend
COPY frontend frontend

# Student code runs as an unprivileged user, never root.
RUN useradd --create-home --uid 10001 cogniq && chown -R cogniq /app
USER cogniq
WORKDIR /app/backend

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/ready', timeout=4).status == 200 else 1)"

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY:-2}"]
