FROM python:3.13-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && chown 65532:65532 /app
COPY main.py .
USER 65532:65532
CMD ["python", "-u", "main.py"]
