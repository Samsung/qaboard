# The embeddings service of QA-Board's smart search: see README.md
FROM python:3.12-slim

# Behind a proxy that re-signs TLS (sites pass these from their compose overlay's build args, like the backend's):
# pip and the model's download from Hugging Face go through PROXY_URL and trust CA_CERT_URL's CA. No-ops when empty.
ARG PROXY_URL=""
ARG CA_CERT_URL=""
ARG NO_PROXY=""
ENV HTTP_PROXY=${PROXY_URL} http_proxy=${PROXY_URL} \
    HTTPS_PROXY=${PROXY_URL} https_proxy=${PROXY_URL} \
    NO_PROXY=${NO_PROXY} no_proxy=${NO_PROXY}
RUN if [ -n "$PROXY_URL" ]; then echo "Acquire::http::Proxy \"$PROXY_URL\";" >> /etc/apt/apt.conf; fi && \
    if [ -n "$CA_CERT_URL" ]; then \
      apt-get update -qq && apt-get install -y --no-install-recommends ca-certificates wget && \
      rm -rf /var/lib/apt/lists/* && \
      wget -q "$CA_CERT_URL" -P /usr/local/share/ca-certificates/ && update-ca-certificates; \
    fi
# The system's CAs (with CA_CERT_URL's): pip and requests otherwise use certifi's, httpx (huggingface_hub) SSL_CERT_FILE
ENV PIP_CERT=/etc/ssl/certs/ca-certificates.crt \
    REQUESTS_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    CURL_CA_BUNDLE=/etc/ssl/certs/ca-certificates.crt

# CPU-only PyTorch by default (~800 MB smaller). For NVIDIA GPUs: --build-arg TORCH_INDEX=https://download.pytorch.org/whl/cu124
ARG TORCH_INDEX=https://download.pytorch.org/whl/cpu
RUN pip install --no-cache-dir --index-url "$TORCH_INDEX" torch torchvision \
 && pip install --no-cache-dir "open_clip_torch>=2.24" pillow numpy
# Models are downloaded on first start into $HF_HOME/hub: keep it in a volume. Without internet, copy a download
# there and set HF_HUB_OFFLINE=1 (website/docs/backend-admin/smart-search.mdx)
ENV HF_HOME=/models
WORKDIR /app
COPY server.py .
RUN useradd --uid 1000 --create-home embeddings && mkdir -p /models && chown embeddings /models
USER embeddings
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=300s CMD python -c "import urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:8000/health', timeout=5)"
CMD ["python", "server.py"]
