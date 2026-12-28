#!/bin/bash
# $ROLE: controller, login or node
set -eu
source "$COMMON/container-setup.sh"
sed -i -e 's/^DB_HOSTNAME=.*/DB_HOSTNAME="controller"/' -e 's/^SERVER_HOSTNAME=.*/SERVER_HOSTNAME="controller"/' \
       -e 's/^DB_BASE_PASSWD=.*/DB_BASE_PASSWD="oar"/' -e 's/^DB_BASE_PASSWD_RO=.*/DB_BASE_PASSWD_RO="oar_ro"/' \
       -e 's/^DB_BASE_LOGIN_RO=.*/DB_BASE_LOGIN_RO="oar_ro"/' /etc/oar/oar.conf
# no cpusets: nodes are containers of the same machine
sed -i 's/^JOB_RESOURCE_MANAGER_PROPERTY_DB_FIELD/#&/' /etc/oar/oar.conf
mkdir -p /run/sshd
# OAR closes every file descriptor it may have when it starts
ulimit -n 1024
case "$ROLE" in
  controller)
    conf=/etc/postgresql/17/main
    echo "listen_addresses = '*'" > $conf/conf.d/lab.conf
    echo "host oar all samenet md5" >> $conf/pg_hba.conf
    sed -i '1i host oar all samenet md5' $conf/pg_hba.conf
    service postgresql start
    until su postgres -c 'psql -c "select 1"' >/dev/null 2>&1; do sleep 1; done
    if [ ! -e /var/lib/oar/.created ]; then
      oar-database --create --db-is-local --force-yes
      touch /var/lib/oar/.created
    fi
    rm -f /var/run/oar-server.pid
    /usr/sbin/oar-server
    sleep 2
    oarproperty -a core || true
    for node in node1 node2; do
      for core in 1 2 3 4; do
        oarnodesetting -a -h $node -p core=${node#node}$core
      done
    done
    ;;
  node) /usr/sbin/sshd -f /etc/oar/sshd_config ;;
esac
exec sleep infinity
