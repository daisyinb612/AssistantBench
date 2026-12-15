FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* \
    && pip install --no-cache-dir websockets==15.0.1
WORKDIR /srv
COPY replay.py .
CMD ["python", "replay.py", "/source/video.mp4"]
