# Grid Engine from Debian's packages (Son of Grid Engine 8.1.9)
ARG DEBIAN=trixie-20261218-slim
FROM debian:${DEBIAN}
RUN apt-get update && \
    echo 'gridengine-client shared/gridengineconfig boolean false' | debconf-set-selections && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      gridengine-master gridengine-exec gridengine-client environment-modules git procps psmisc && \
    rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["bash", "/entrypoint.sh"]
