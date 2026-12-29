#!/bin/bash
# $ROLE: controller, login or node
set -eu
source "$COMMON/container-setup.sh"
is() { [ "$ROLE" = "$1" ] && echo 1 || echo 0; }
cat > /etc/pbs.conf <<C
PBS_SERVER=controller
PBS_EXEC=/opt/pbs
PBS_HOME=/var/spool/pbs
PBS_START_SERVER=$(is controller)
PBS_START_SCHED=$(is controller)
PBS_START_COMM=$(is controller)
PBS_START_MOM=$(is node)
PBS_CORE_LIMIT=unlimited
C
source /etc/profile.d/modules.sh
if [ "$ROLE" != login ]; then
  /opt/pbs/libexec/pbs_postinstall "$([ "$ROLE" = node ] && echo execution || echo server)" 23.06.06 /opt/pbs /var/spool/pbs "" sameconf
  chmod 4755 /opt/pbs/sbin/pbs_iff /opt/pbs/sbin/pbs_rcp
fi
if [ "$ROLE" = node ]; then
  # the jobs' output files are in a folder that all machines see: copied, not sent with scp
  printf '$clienthost controller\n$usecp *:/ /\n$enforce mem\n' > /var/spool/pbs/mom_priv/config
fi
chmod 4755 /opt/pbs/sbin/pbs_iff /opt/pbs/sbin/pbs_rcp
if [ "$ROLE" != login ]; then
  /opt/pbs/libexec/pbs_init.d start
fi
if [ "$ROLE" = controller ]; then
  # an operator may cancel the jobs of others, as the QA-Board server does
  qmgr=/opt/pbs/bin/qmgr
  until $qmgr -c 'list server' >/dev/null 2>&1; do sleep 1; done
  $qmgr <<'Q'
create queue short queue_type=execution
set queue short enabled=true, started=true
set server default_queue = short
set server flatuid = true
set server job_history_enable = true
set server scheduler_iteration = 5
set server operators = root@login
create node node1
create node node2
Q
fi
exec sleep infinity
