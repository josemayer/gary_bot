FROM python:3.12-slim-trixie
ENV PYTHONUNBUFFERED=1

# ffmpeg: audio streaming | nodejs: JS runtime yt-dlp needs to solve YouTube challenges
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential libffi-dev ffmpeg nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /gary
COPY requirements.txt .

RUN pip install --upgrade pip && pip install -r requirements.txt

CMD ["python3", "bot.py"]
