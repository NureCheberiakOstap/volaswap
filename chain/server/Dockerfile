FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app/server
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY ml/dexfee/ ../ml/dexfee/
COPY ml/models/ ../ml/models/
COPY ml/results/*.csv ../ml/results/
COPY server/volaswap/ volaswap/
COPY web/ ../web/
ENV PYTHONPATH=/app/server:/app/ml PYTHONUNBUFFERED=1
