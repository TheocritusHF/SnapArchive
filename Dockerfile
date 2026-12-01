FROM python:3.15-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY snaparchive ./snaparchive
ENV PYTHONUNBUFFERED=1
CMD ["python", "-m", "snaparchive", "watch"]
