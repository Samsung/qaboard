# The embeddings service of QA-Board's smart search: see README.md
FROM python:3.12-slim
# CPU-only PyTorch by default (~800 MB smaller). For NVIDIA GPUs: --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir --index-url "$TORCH_INDEX" torch torchvision \
 && pip install --no-cache-dir "open_clip_torch>=2.24" pillow numpy
# models are downloaded on first start: keep them in a volume
ENV HF_HOME=/models
WORKDIR /app
COPY server.py .
RUN useradd --uid 1000 --create-home embeddings && mkdir -p /models && chown embeddings /models
USER embeddings
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s CMD python -c "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8000/health', timeout=5)"
CMD ["python", "server.py"]
