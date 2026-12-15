FROM python:3.12-slim-trixie
ENV PYTHONUNBUFFERED=1

# ffmpeg: audio streaming (the deno JS runtime for yt-dlp comes from requirements.txt)
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libffi-dev ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /gary
COPY requirements.txt .

RUN pip install --upgrade pip && pip install -r requirements.txt

CMD ["python3", "bot.py"]
