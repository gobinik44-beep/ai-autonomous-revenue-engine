FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    AARE_SANDBOX=true

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8790
CMD ["sh", "-c", "uvicorn app:app --host 0.0.0.0 --port ${PORT:-8790} --workers 1"]
