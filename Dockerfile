FROM quay.io/jupyter/pyspark-notebook:latest

USER root
RUN apt-get update && apt-get install -y --no-install-recommends \
    wamerican \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

USER ${NB_UID}
RUN pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu torch torchvision && \
    pip install --no-cache-dir \
    opencv-python-headless \
    ultralytics \
    transformers \
    timm \
    einops \
    sentence-transformers \
    rapidfuzz \
    boto3 \
    mysql-connector-python
