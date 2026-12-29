#!/bin/bash
# $ROLE: controller, login or node
set -eu
source "$COMMON/container-setup.sh"
echo "qaboard-realworld-not-a-secret-0123456789" > /etc/munge/munge.key
chown munge /etc/munge/munge.key; chmod 400 /etc/munge/munge.key
su munge -s /bin/bash -c munged
case "$ROLE" in
  controller) exec slurmctld -D ;;
  node) exec slurmd -D ;;
  login) exec sleep infinity ;;
esac
