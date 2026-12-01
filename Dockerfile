FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
WORKDIR /service
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY __init__.py api.py graphs.py storage.py vault.py worker.py ./autodl_workflows/
EXPOSE 6008
CMD ["uvicorn", "autodl_workflows.api:app", "--host", "0.0.0.0", "--port", "6008", "--workers", "1"]
