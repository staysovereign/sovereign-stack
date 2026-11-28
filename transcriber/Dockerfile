FROM python:3.12-slim

WORKDIR /app
COPY transcriber/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY transcriber/app.py .

# Model weights are downloaded once (from Hugging Face) into this volume.
ENV HF_HOME=/models
EXPOSE 9000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "9000"]
