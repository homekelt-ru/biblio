FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    LIBRARY_PATH=/books \
    CONFIG_DIR=/config

WORKDIR /srv

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8084

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8084", \
     "--proxy-headers", "--forwarded-allow-ips=*"]