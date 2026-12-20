#!/bin/sh
# The certificate authorities nginx trusts for projects' buckets (/__qaboard/object, snippets/qaboard-files-server.conf):
# `bucket-cas.sh <nginx folder> [system bundle]`, run by configure.sh on the configuration it generates.
#   - the system's (the image's ca-certificates: Amazon S3, R2 and other public storages),
#   - and $QABOARD_BUCKET_CA_FILE's, a PEM file of more, e.g. the private CA of a MinIO or Ceph on your network.
# The backend trusts the same for its own requests to buckets (backend/buckets.py ca_bundle): set the variable for
# both, with the file at the same path. Docs: website/docs/backend-admin/uploads.mdx#buckets-tls
# Writes <nginx folder>/qaboard-bucket-cas.pem and snippets/qaboard-bucket-tls.conf. Without any CA, nginx reads no
# bucket (502) rather than read them unverified. An unreadable $QABOARD_BUCKET_CA_FILE stops the proxy, with an error.
set -e
dir="$1"
system="${2:-/etc/ssl/certs/ca-certificates.crt}"
if [ -z "$dir" ] || [ ! -d "$dir/snippets" ]; then
  echo "usage: bucket-cas.sh <nginx folder, with snippets/> [system CA bundle]" >&2
  exit 2
fi
bundle="$dir/qaboard-bucket-cas.pem"
snippet="$dir/snippets/qaboard-bucket-tls.conf"
# new files, never written through a link to the repository's
rm -f "$bundle" "$snippet"
: > "$bundle"
if [ -r "$system" ]; then
  cat "$system" >> "$bundle"
fi
if [ -n "$QABOARD_BUCKET_CA_FILE" ]; then
  if [ ! -r "$QABOARD_BUCKET_CA_FILE" ] || ! grep -q -- "-----BEGIN CERTIFICATE-----" "$QABOARD_BUCKET_CA_FILE"; then
    echo "ERROR: QABOARD_BUCKET_CA_FILE=$QABOARD_BUCKET_CA_FILE isn't a readable PEM file of certificates: mount it in the proxy, or unset it (services/nginx/bucket-cas.sh)" >&2
    exit 1
  fi
  # a bundle without a final newline would glue its last line to the next certificate
  echo >> "$bundle"
  cat "$QABOARD_BUCKET_CA_FILE" >> "$bundle"
fi
if grep -q -- "-----BEGIN CERTIFICATE-----" "$bundle"; then
  # relative to nginx's configuration folder; the URL's host is checked, as signed (proxy_ssl_name in the location)
  cat > "$snippet" <<EOF
proxy_ssl_verify on;
proxy_ssl_verify_depth 4;
proxy_ssl_trusted_certificate qaboard-bucket-cas.pem;
EOF
else
  echo "WARNING: no CA certificates ($system, QABOARD_BUCKET_CA_FILE): the proxy reads no file from projects' buckets" >&2
  printf '%s\n' "# no CA certificates ($system, QABOARD_BUCKET_CA_FILE): no bucket is read unverified" "return 502;" > "$snippet"
fi
