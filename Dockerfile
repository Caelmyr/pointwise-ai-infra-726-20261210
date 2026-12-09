FROM python:3.11-slim
WORKDIR /app
COPY . /app
ENV PYTHONPATH=/app/src PYTHONDONTWRITEBYTECODE=1
CMD ["python3", "-B", "-m", "pairrelay", "--db", "/data/pairs.sqlite", "serve", "--host", "0.0.0.0"]
