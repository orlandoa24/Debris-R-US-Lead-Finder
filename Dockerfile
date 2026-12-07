# Runs the dashboard and a daily scrape in one container.
FROM mcr.microsoft.com/playwright/python:v1.53.0-noble

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

ENV DEBRIS_DATA_DIR=/app/data \
    PYTHONUNBUFFERED=1
VOLUME ["/app/data"]
EXPOSE 8000

HEALTHCHECK --interval=2m --timeout=10s --start-period=30s \
  CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('PORT', '8000'), timeout=5)"

# Serves the app, then checks permits + bids at the times set in Settings (default 6:15am and 1:15pm
# Eastern), sends the morning email and backs up the database.
CMD ["python", "-m", "debris_leads.scheduler"]
