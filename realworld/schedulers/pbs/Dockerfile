# OpenPBS, built from its sources: its project publishes no image, and no package for Debian or Ubuntu
ARG UBUNTU=jammy-20261214.1
FROM ubuntu:${UBUNTU} AS build
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      gcc g++ make libtool autoconf automake pkg-config swig libhwloc-dev libx11-dev libxt-dev libedit-dev libical-dev \
      libncurses-dev perl postgresql-server-dev-14 python3-dev tcl-dev tk-dev libexpat-dev libssl-dev libxext-dev libxft-dev
ADD --checksum=sha256:689df6caa101422237118d81f9cfb0e6cad432209c77a6b3b8021cf984a91a90 \
  https://github.com/openpbs/openpbs/archive/refs/tags/v23.06.06.tar.gz /tmp/openpbs.tar.gz
RUN mkdir /tmp/openpbs && tar xzf /tmp/openpbs.tar.gz -C /tmp/openpbs --strip-components=1 && cd /tmp/openpbs && \
    ./autogen.sh && ./configure --prefix=/opt/pbs && make -j4 && make install DESTDIR=/out

FROM ubuntu:${UBUNTU}
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      expat libedit2 libical3 libhwloc15 libpython3.10 python3 postgresql postgresql-contrib sudo tcl tk libx11-6 libxt6 libssl3 \
      environment-modules git procps psmisc hostname && \
    rm -rf /var/lib/apt/lists/*
COPY --from=build /out/opt/pbs /opt/pbs
COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["bash", "/entrypoint.sh"]
