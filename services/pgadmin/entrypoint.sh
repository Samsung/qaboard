#!/bin/sh
# Starts pgAdmin with its image's entrypoint. Where pgAdmin trusts nginx to sign QA-Board's admins in
# (AUTHENTICATION_SOURCES=['webserver'], services/nginx/snippets/pgadmin.conf, deployments/sirc/sirc.yml), it also
# creates the account they are signed in as.
#
# nginx signs every admin in as PGADMIN_DEFAULT_EMAIL (X-Pgadmin-User, backend/backend/api/admin_services.py). Since
# 9.18, pgAdmin only signs a header's user in to a "webserver" account, never to the internal account the image
# creates under that name. So, once pgAdmin is up, this adds a webserver account of the same name, and loads
# servers.json for it. Same name, same storage folder: the servers' PassFile (/.pgpass, the image's copy of
# PGPASS_FILE) is found there.
set -u

case "${PGADMIN_CONFIG_AUTHENTICATION_SOURCES:-}" in
  *webserver*)
    (
      # Wait for the image to set up its database and start serving: setup.py must not create the database too.
      # The check must never go through a proxy: images built at the sites carry http_proxy for the outside world,
      # and a proxy answers for 127.0.0.1 too (at SIRC it answered 400, so this check failed for the container's
      # whole life, the webserver account was never made, and admins could only see pgAdmin's own login page).
      # ProxyHandler({}) disables the environment's proxies for this check.
      port="${PGADMIN_LISTEN_PORT:-80}"
      check="
import urllib.request
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
opener.open('http://127.0.0.1:$port/misc/ping', timeout=2)
"
      ready=""
      for _ in $(seq 300); do
        if /venv/bin/python3 -c "$check" 2>/dev/null; then
          ready=1
          break
        fi
        sleep 1
      done
      if [ -z "$ready" ]; then
        echo "qaboard: pgAdmin didn't answer on port $port: QA-Board's admins can't be signed in (no webserver account)" >&2
        exit 1
      fi
      cd /pgadmin4 || exit 1
      # Retry the account creation: pgAdmin that is slow to finish its own setup makes it fail once.
      # add-external-user answers 0 with "User already exists" on a restart: then keep the account's servers.
      servers="${PGADMIN_SERVER_JSON_FILE:-/pgadmin4/servers.json}"
      created=""
      i=0
      until created=$(/venv/bin/python3 setup.py add-external-user "$PGADMIN_DEFAULT_EMAIL" --auth-source webserver --email "$PGADMIN_DEFAULT_EMAIL" --admin --active 2>&1); do
        i=$((i + 1))
        if [ "$i" -ge 12 ]; then
          echo "qaboard: couldn't create the webserver account $PGADMIN_DEFAULT_EMAIL: QA-Board's admins can't be signed in: $created" >&2
          exit 1
        fi
        echo "qaboard: the webserver account isn't made yet, retrying in 5s: $created" >&2
        sleep 5
      done
      echo "qaboard: webserver account $PGADMIN_DEFAULT_EMAIL: $(echo "$created" | tail -n 1)"
      case "$created" in
        *"already exists"*) ;;
        *)
          if [ -f "$servers" ]; then
            /venv/bin/python3 setup.py load-servers "$servers" --user "$PGADMIN_DEFAULT_EMAIL" --auth-source webserver
          fi
          ;;
      esac
    ) &
    ;;
esac

exec /entrypoint.sh "$@"
