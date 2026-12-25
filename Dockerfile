FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLASK_APP=run.py \
    FLASK_ENV=production \
    FLASK_DEBUG=0 \
    PORT=8000

RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p instance uploads instance/logs

EXPOSE 8000

# Run migrations via Render Pre-Deploy Command (or keep `flask db upgrade` here
# only if pre-deploy is unavailable). Seed commands are intentionally NOT run on
# every cold start to keep startup fast and avoid unnecessary DB queries.
CMD ["sh", "-c", "exec gunicorn run:app --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 120 --access-logfile - --error-logfile -"]
