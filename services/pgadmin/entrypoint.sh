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
      # Wait for the image to set up its database and start serving: setup.py must not create the database too
      port="${PGADMIN_LISTEN_PORT:-80}"
      ready=""
      for _ in $(seq 300); do
        if /venv/bin/python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:$port/misc/ping', timeout=2)" 2>/dev/null; then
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
      created=$(/venv/bin/python3 setup.py add-external-user "$PGADMIN_DEFAULT_EMAIL" --auth-source webserver \
                --email "$PGADMIN_DEFAULT_EMAIL" --admin --active 2>&1)
      echo "qaboard: webserver account $PGADMIN_DEFAULT_EMAIL: $created"
      case "$created" in
        *"already exists"*) ;;  # a restart: keep its servers, admins may have added some
        *)
          servers="${PGADMIN_SERVER_JSON_FILE:-/pgadmin4/servers.json}"
          if [ -f "$servers" ]; then
            /venv/bin/python3 setup.py load-servers "$servers" --user "$PGADMIN_DEFAULT_EMAIL" --auth-source webserver
          fi
          ;;
      esac
    ) &
    ;;
esac

exec /entrypoint.sh "$@"
