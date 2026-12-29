#!/bin/bash
# $ROLE: controller, login or node
set -eu
source "$COMMON/container-setup.sh"
export SGE_ROOT=/var/lib/gridengine SGE_CELL=default
common=$SGE_ROOT/$SGE_CELL/common
if [ "$ROLE" = controller ]; then
  su -s /bin/sh -c "/usr/share/gridengine/scripts/init_cluster $SGE_ROOT $SGE_CELL /var/spool/gridengine/spooldb sgeadmin" sgeadmin
else
  # the controller writes it in the folder they share
  until [ -s $common/act_qmaster ]; do sleep 1; done
fi
case "$ROLE" in
  controller)
    /etc/init.d/gridengine-master start
    until qconf -sh >/dev/null 2>&1; do sleep 1; done
    cd /tmp
    qconf -am root || true
    for host in login node1 node2; do qconf -ah $host || true; done
    # the nodes too: with --no-wait, the driver job submits the workers' from its node
    qconf -as login,node1,node2
    for host in node1 node2; do
      printf 'hostname %s\nload_scaling NONE\ncomplex_values NONE\nuser_lists NONE\nxuser_lists NONE\nprojects NONE\nxprojects NONE\nusage_scaling NONE\nreport_variables NONE\n' $host > host
      qconf -Ae host
    done
    printf 'group_name @allhosts\nhostlist node1 node2\n' > group; qconf -Ahgrp group
    # a parallel environment: how a job asks for several cores of a machine
    printf 'pe_name smp\nslots 999\nuser_lists NONE\nxuser_lists NONE\nstart_proc_args /bin/true\nstop_proc_args /bin/true\nallocation_rule $pe_slots\ncontrol_slaves FALSE\njob_is_first_task TRUE\nurgency_slots min\naccounting_summary FALSE\nqsort_args NONE\n' > pe; qconf -Ap pe
    sed -e 's/^qname .*/qname short.q/' -e 's/^hostlist .*/hostlist @allhosts/' -e 's/^slots .*/slots 4/' -e 's/^pe_list .*/pe_list smp/' \
        -e 's/^shell .*/shell \/bin\/bash/' -e 's/^shell_start_mode .*/shell_start_mode unix_behavior/' -e 's/^load_thresholds .*/load_thresholds NONE/' <(EDITOR=cat qconf -aq short.q 2>/dev/null) > queue
    qconf -Aq queue
    ;;
  node)
    until getent hosts controller >/dev/null; do sleep 1; done
    # the controller adds its nodes as it starts
    until qconf -sel 2>/dev/null | grep -q "$(hostname)"; do sleep 1; done
    /etc/init.d/gridengine-exec start
    ;;
esac
exec sleep infinity
