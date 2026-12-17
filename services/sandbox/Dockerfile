FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir docker==7.1.0 fastapi==0.128.0 prometheus-client==0.22.1 uvicorn==0.34.3
COPY runner.py .
CMD ["uvicorn", "runner:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
