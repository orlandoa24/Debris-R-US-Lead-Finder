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

# Scrape at startup, then every day at 6:15am and 1:15pm Eastern, while serving the dashboard.
CMD ["python", "-m", "debris_leads.scheduler"]
