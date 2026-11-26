FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY agent.py .

# Defaults for "agent in Docker, Noyau + Mosquitto + InfluxDB on the same PC".
# Override any of them with -e at docker run (see README).
ENV PYTHONUNBUFFERED=1 \
    DB_FILE=/app/data/agent.db \
    NOYAU_URL=http://host.docker.internal:8000 \
    MQTT_HOST=host.docker.internal \
    MQTT_PORT=1883 \
    INFLUX_URL=http://host.docker.internal:8086

RUN mkdir -p /app/data
VOLUME ["/app/data"]

EXPOSE 8001

HEALTHCHECK CMD python -c "import httpx; httpx.get('http://localhost:8001/health').raise_for_status()" || exit 1

CMD ["uvicorn", "agent:app", "--host", "0.0.0.0", "--port", "8001"]
