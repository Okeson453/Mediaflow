#!/bin/sh
set -eu

: "${PROXY_USERNAME:?PROXY_USERNAME is required}"
: "${PROXY_PASSWORD:?PROXY_PASSWORD is required}"
PROXY_TLS_HOST="${PROXY_TLS_HOST:-localhost}"

case "$PROXY_USERNAME" in
  *[!A-Za-z0-9_.-]*|'') echo "Invalid PROXY_USERNAME" >&2; exit 1 ;;
esac
if [ "${#PROXY_PASSWORD}" -lt 24 ]; then
  echo "PROXY_PASSWORD must be at least 24 characters" >&2
  exit 1
fi

printf '%s\n' "$PROXY_PASSWORD" | htpasswd -i -B -c /etc/squid/passwd "$PROXY_USERNAME" >/dev/null
chown root:proxy /etc/squid/passwd
chmod 0640 /etc/squid/passwd

if [ -n "${PROXY_TLS_CERT_B64:-}" ] && [ -n "${PROXY_TLS_KEY_B64:-}" ]; then
  printf '%s' "$PROXY_TLS_CERT_B64" | base64 -d > /run/secrets/tls.crt
  printf '%s' "$PROXY_TLS_KEY_B64" | base64 -d > /run/secrets/tls.key
else
  openssl req -x509 -nodes -days 30 -newkey rsa:3072 \
    -keyout /run/secrets/tls.key \
    -out /run/secrets/tls.crt \
    -subj "/CN=$PROXY_TLS_HOST" \
    -addext "subjectAltName=DNS:$PROXY_TLS_HOST" >/dev/null 2>&1
fi
chmod 0600 /run/secrets/tls.key
chmod 0644 /run/secrets/tls.crt

exec squid -N -f /etc/squid/squid.conf
