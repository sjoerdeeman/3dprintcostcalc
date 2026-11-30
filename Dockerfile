FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data \
    PORT=8080

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY calc.py storage.py server.py auth.py bambu_kleuren.json ./
COPY templates ./templates
COPY static ./static
COPY tools/bambu_export.py ./tools/bambu_export.py

ARG APP_VERSION=dev
ENV APP_VERSION=${APP_VERSION}

VOLUME ["/data"]
EXPOSE 8080
CMD ["python", "server.py"]
