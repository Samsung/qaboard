#!/bin/bash
# $ROLE: controller, login or node
set -eu
source "$COMMON/container-setup.sh"
case "$ROLE" in
  controller) export CONDOR_ROLE=CentralManager ;;
  login) export CONDOR_ROLE=Submit ;;
  node) export CONDOR_ROLE=Execute ;;
esac
# the commands people run read the same configuration
sed -i "s/\$ENV(CONDOR_ROLE)/$CONDOR_ROLE/" /etc/condor/config.d/10-pool.conf
exec condor_master -f
