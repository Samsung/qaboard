# OAR from Debian's packages
ARG DEBIAN=trixie-20261218-slim
FROM debian:${DEBIAN}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      oar-server oar-server-pgsql oar-node oar-user oar-user-pgsql postgresql libyaml-perl libjson-perl openssh-server environment-modules git procps psmisc iproute2 && \
    rm -rf /var/lib/apt/lists/*
COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["bash", "/entrypoint.sh"]
