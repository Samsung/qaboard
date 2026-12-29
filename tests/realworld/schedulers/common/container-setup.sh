# Sourced by the containers' entrypoints: the user, a module, and the way to the QA-Board server
if owner=$(getent passwd "$ALICE_UID") && [ "${owner%%:*}" != alice ]; then
  userdel "${owner%%:*}"  # an image's own user
fi
id alice >/dev/null 2>&1 || useradd --uid "$ALICE_UID" --home-dir "$ALICE_HOME" --shell /bin/bash alice
# The addresses resolve to the machines' names: docker's DNS answers <container>.<network>, that Grid Engine refuses
for machine in $MACHINES; do
  if [ "$machine" != "$(hostname)" ]; then
    until address=$(getent hosts "$machine"); do sleep 0.5; done
    echo "${address%% *} $machine" >> /etc/hosts
  fi
done
mkdir -p /opt/modulefiles
cat > /opt/modulefiles/denoiser <<'M'
#%Module1.0
setenv DENOISER_VERSION 2.4
M
# localhost:$SERVER_PORT here is the server of the machine that runs the containers, through a socket in a shared folder
"$PYTHON" "$COMMON/forward.py" tcp "$SERVER_PORT" /run/qaboard/server.sock &
