#!/bin/sh
# Generates /etc/nginx from this folder (mounted at /tmp/etc/nginx) and the site's /tmp/deployment/nginx/conf.d
#   configure.sh            at startup, see the proxy's command in docker-compose.yml
#   configure.sh --reload [SERVERS]   applies config changes without downtime (used by deployments/deploy.py).
#                           SERVERS: replaces upstreams/backend.conf, the backend's replicas that get requests. Then
#                           it waits until nginx uses them, so that the others can be stopped
#                           Exits with 1 if the new config is invalid (we keep the current one),
#                           with 2 if it's valid but nginx couldn't reload (restarting the container is safe)
set -e
started=$(date +%s)
rm -rf /etc/nginx.new /etc/nginx.old
# -L: kubernetes mounts ConfigMaps as symlinks
cp -rL /tmp/etc/nginx /etc/nginx.new
if [ -d /tmp/deployment/nginx/conf.d/ ]; then
  cp -rL /tmp/deployment/nginx/conf.d/* /etc/nginx.new/conf.d/
fi
# only our variables: nginx's own ($remote_addr...) stay
envsubst '${NGINX_USER}' < /etc/nginx.new/nginx.conf.template > /etc/nginx.new/nginx.conf
# QABOARD_SANDBOX_HTML: users' HTML files can't act as whoever opens them (conf.d/qaboard-files.conf). On by default
case "$(printf %s "${QABOARD_SANDBOX_HTML:-true}" | tr '[:upper:]' '[:lower:]')" in
  0|false|no|off) sandbox_html=off ;;
  *) sandbox_html=on ;;
esac
echo "map \$host \$qaboard_sandbox_html { default $sandbox_html; }" > /etc/nginx.new/conf.d/qaboard-sandbox-html.conf
# QABOARD_FRAME_HTML: users' HTML, SVG and XML files opened in a tab show in QA-Board's file page, in a frame that
# says who uploaded them (conf.d/qaboard-files.conf). On by default, only with QABOARD_SANDBOX_HTML: it runs their
# scripts sandboxed
case "$(printf %s "${QABOARD_FRAME_HTML:-true}" | tr '[:upper:]' '[:lower:]')" in
  0|false|no|off) frame_html=off ;;
  *) frame_html=$sandbox_html ;;
esac
# Users' files on hosts of their own (QABOARD_FILES_URL, snippets/qaboard-files-host.conf): their names, and the app's URL.
# There, files are served as they are, never in the file page
sh /etc/nginx.new/files-host.sh /etc/nginx.new
echo "map \$qaboard_on_files_host \$qaboard_frame_html { default $frame_html; 1 off; }" > /etc/nginx.new/conf.d/qaboard-frame-html.conf
# The limits per client on files (QABOARD_FILES_*), and who the client is (QABOARD_TRUSTED_PROXY_HOPS). Off unless set
sh /etc/nginx.new/limits.sh /etc/nginx.new
# The CAs nginx verifies projects' buckets with: the system's, and QABOARD_BUCKET_CA_FILE's (services/nginx/bucket-cas.sh)
sh /etc/nginx.new/bucket-cas.sh /etc/nginx.new
# The DNS servers nginx asks for the hosts it only learns with a request: projects' buckets (/__qaboard/object in
# snippets/qaboard-files-server.conf). The container's own (Docker's, the cluster's), or $NGINX_RESOLVER. In a
# snippet only that location includes, not in http: a site's conf.d may set its own `resolver` there ("duplicate").
# Not scoped IPv6 addresses (fe80::1%eth0): nginx can't parse them. Always written, so that the include never fails
resolvers="${NGINX_RESOLVER:-$(awk '$1 == "nameserver" && $2 !~ /%/ { print ($2 ~ /:/ ? "[" $2 "]" : $2) }' /etc/resolv.conf | tr '\n' ' ')}"
if [ -n "$resolvers" ]; then
  echo "resolver $resolvers valid=30s;" > /etc/nginx.new/snippets/qaboard-resolver.conf
else
  echo "# no DNS server found in /etc/resolv.conf: set NGINX_RESOLVER to read files from projects' buckets" > /etc/nginx.new/snippets/qaboard-resolver.conf
fi
# Without IPv6 (disabled in the kernel), nginx can't start with "listen [::]:80"
if [ ! -e /proc/net/if_inet6 ]; then
  sed -i '/^\s*listen\s*\[::\]/d' /etc/nginx.new/conf.d/*.conf
fi
if [ -n "$2" ]; then printf '%s\n' "$2" > /etc/nginx.new/upstreams/backend.conf; fi
if [ -d /etc/nginx ]; then mv /etc/nginx /etc/nginx.old; fi
mv /etc/nginx.new /etc/nginx

if [ "$1" = "--reload" ]; then
  written=$(date +%s)
  if nginx -t -q; then
    # When it reads its configuration, nginx resolves the names of all the servers it proxies to, one after the other.
    # Not `nginx -s reload`: it reads it all again, only to send this signal
    pid=$(cat /tmp/nginx.pid) || exit 2
    workers() { grep -ls "^PPid:[[:space:]]*$pid\$" /proc/[0-9]*/status | sort; }
    before=$(workers)
    kill -HUP "$pid" || exit 2
    checked=$(date +%s)
    if [ $((checked - started)) -ge 2 ]; then
      echo "nginx's configuration: written in $((written - started))s, checked in $((checked - written))s (when that's slow: the DNS, for the names it proxies to)"
    fi
    if [ -n "$2" ]; then
      # nginx starts new workers once it has read its configuration, as slowly as `nginx -t` just did
      deadline=$((checked + checked - written + 10))
      until workers | grep -qvxF "$before"; do
        if [ "$(date +%s)" -gt "$deadline" ]; then
          echo "WARNING: nginx still has its previous configuration $((deadline - checked))s after its reload, see /tmp/error.log" >&2
          break
        fi
        sleep 0.2
      done
    fi
  else
    echo "ERROR: invalid nginx configuration, keeping the current one" >&2
    rm -rf /etc/nginx
    mv /etc/nginx.old /etc/nginx
    exit 1
  fi
fi
