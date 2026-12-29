# Slurm from Debian's packages: one image for the controller, the login node and the compute nodes
ARG DEBIAN=trixie-20261218-slim
FROM debian:${DEBIAN}
RUN apt-get update && apt-get install -y --no-install-recommends \
      slurmctld slurmd slurm-client munge environment-modules git procps psmisc && \
    rm -rf /var/lib/apt/lists/* && \
    mkdir -p /etc/slurm /var/spool/slurmctld /var/spool/slurmd /run/munge /var/log/slurm && \
    chown slurm /var/spool/slurmctld /var/log/slurm && chown munge /run/munge
COPY slurm.conf cgroup.conf gres.conf /etc/slurm/
COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["bash", "/entrypoint.sh"]
