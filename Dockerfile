FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV EVOXIS_HOST=0.0.0.0 EVOXIS_DATA_DIR=/data
VOLUME /data
EXPOSE 8000
WORKDIR /app/backend
CMD ["python", "-m", "evoxis"]
