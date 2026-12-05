FROM python:3.10-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY epg.py .
COPY proxy.py .

CMD ["sh", "-c", "waitress-serve --bind 0.0.0.0:${PORT:-5000} --workers 1 --threads 4 proxy:app"]
