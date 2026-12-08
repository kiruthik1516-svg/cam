FROM python:3.11-slim

WORKDIR /app

# Install system dependencies for OpenCV and builds
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libgl1 \
    libglib2.0-0 \
    curl \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --default-timeout=300 --retries=10 -r requirements.txt

# Models are mounted at runtime via ./models:/app/models (Apache-2.0 / MIT commercial weights).

COPY backend/ ./backend/
COPY facial_recognition/ ./facial_recognition/
COPY engine_v2/ ./engine_v2/

ENV PYTHONPATH=/app/backend:/app

EXPOSE 1223

# X-Forwarded-For is honoured only from the proxies in FORWARDED_ALLOW_IPS (uvicorn reads that variable;
# default 127.0.0.1). "--forwarded-allow-ips=*" let any client pick its own address.
CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "1223", "--proxy-headers"]
