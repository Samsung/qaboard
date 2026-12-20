#!/bin/sh
# Users' files on hosts of their own, QABOARD_FILES_URL (snippets/qaboard-files-host.conf, backend/files_host.py): a base
# like https://files.example.org, each project's files at https://<label>.files.example.org. Writes
# <nginx folder>/conf.d/qaboard-files-host-names.conf: which hosts are files hosts, their label, and where their files
# open in the app (QABOARD_URL). Unset, the server serves the files as before. Run by configure.sh; exits with 1 on
# invalid values.
#   sh files-host.sh /etc/nginx.new
set -e
out="$1/conf.d/qaboard-files-host-names.conf"
fail() {
  echo "ERROR: $1" >&2
  exit 1
}
# lower case host, after the scheme and before an optional port; no path (the files are at /s/ there)
host_of() {
  printf %s "$1" | sed -n 's#^[Hh][Tt][Tt][Pp][Ss]\{0,1\}://\([A-Za-z0-9.-]\{1,\}\)\(:[0-9]\{1,5\}\)\{0,1\}$#\1#p' | tr '[:upper:]' '[:lower:]'
}
files_url="$(printf %s "${QABOARD_FILES_URL:-}" | sed 's#/*$##')"
app_url="$(printf %s "${QABOARD_URL:-}" | sed 's#/*$##')"
files_host=""
if [ -n "$files_url" ]; then
  files_host="$(host_of "$files_url")"
  [ -n "$files_host" ] || fail "QABOARD_FILES_URL=$files_url: set it like https://files.example.net (a host name, no path), with DNS for *.files.example.net."
  # the files hosts send who must sign in to the same file in the app
  printf %s "$app_url" | grep -Eq '^https?://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~/-]*)?$' \
    || fail "QABOARD_FILES_URL needs QABOARD_URL, the URL people open QA-Board at (e.g. https://qaboard.example.com), for the proxy too."
  app_host="$(printf %s "$app_url" | sed 's#^[A-Za-z]*://\([^/:]*\).*#\1#' | tr '[:upper:]' '[:lower:]')"
  case "$app_host" in
    "$files_host"|*".$files_host") fail "QABOARD_FILES_URL's hosts include QA-Board's own ($app_host): users' files need hosts of their own." ;;
  esac
else
  app_url=""
fi
escaped="$(printf %s "$files_host" | sed 's/[.]/\\./g')"
{
  echo "# Written by files-host.sh from QABOARD_FILES_URL and QABOARD_URL, see snippets/qaboard-files-host.conf"
  echo "map \$host \$qaboard_on_files_host {"
  echo "  default \"\";"
  if [ -n "$files_host" ]; then
    echo "  $files_host 1;"
    echo "  \"~\\.$escaped\$\" 1;"
  fi
  echo "}"
  echo "# a project's host: its label (backend/files_host.py label_of). Other names under the base serve nothing"
  echo "map \$host \$qaboard_files_label {"
  echo "  default \"\";"
  if [ -n "$files_host" ]; then
    echo "  \"~^(?<qaboard_files_host_label>[a-z2-7]{16})\\.$escaped\$\" \$qaboard_files_host_label;"
  fi
  echo "}"
  echo "map \$host \$qaboard_files_url { default \"$files_url\"; }"
  echo "map \$host \$qaboard_app_url { default \"$app_url\"; }"
} > "$out"
